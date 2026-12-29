// The latest finished request of the conversation's own agent, read from the events the page
// already holds. The server reads the same request for the Context tab (`context_profile.py`), but
// derives a running attempt's whole profile each time. The size, the window and the compaction here
// follow the server's rules for each agent, so the header and the tab agree. A window is only ever
// one an agent reported.

import { asParsedRecord } from '../trajectory/payload';
import { asRecord } from '@/lib/record';
import { rawNotification } from '../trajectory/trajectoryProtocol';
import type { AgentJobApi } from '@/lib/api/agents';
import { scopeOf, jobIdOf } from '../trajectory/trajectoryStepIdentity';
import type { StoredEvent } from '../trajectory/trajectorySteps';

interface MeasuredTools {
  count: number;
  /** Estimated from characters. */
  tokens: number;
}

export interface LatestRequest {
  /** The request's whole input, cache reads and writes included; null when not reported. */
  tokens: number | null;
  window: number | null;
  /** The window was reported by an earlier run on the same agent and model. */
  windowFromEarlierRun: boolean;
  /** The agent compacted the conversation after this request. */
  compactedAfter: boolean;
  /** The tool schemas this request's attempt sent; null when nothing measured them. */
  tools: MeasuredTools | null;
}

interface Request {
  /** Null when the endpoint reported no size: it is never 0, since no input is empty. */
  tokens: number | null;
  window: number | null;
}

type Payload = Record<string, unknown>;

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

/** An input whose cache reads and writes are counted beside it. */
function splitInput(input: unknown, read: unknown, write: unknown): Request | null {
  const uncached = count(input);
  if (uncached === null) return null;
  const tokens = uncached + (count(read) ?? 0) + (count(write) ?? 0);
  return { tokens: tokens || null, window: null };
}

/** The records Claude Code puts a response's usage on. */
const CLAUDE_BLOCKS = new Set(['message', 'thinking', 'tool_use', 'tool_result', 'user_message']);

function claudeRequest(payload: Payload): Request | null {
  if (payload.usage_scope === 'attempt') return null;
  const usage = asRecord(payload.usage);
  return splitInput(
    usage.input_tokens,
    usage.cache_read_input_tokens,
    usage.cache_creation_input_tokens,
  );
}

/**
 * Whether Codex sent its own estimate of the context, as it does after compacting, and no request
 * (`codex_usage_is_estimate` on the server). A request without counts has no total either.
 */
function isEstimate(usage: Payload): boolean {
  return [usage.last, usage.total].map(asRecord).some((counts) => {
    const { inputTokens, outputTokens, totalTokens } = counts;
    return inputTokens === 0 && outputTokens === 0 && Boolean(count(totalTokens));
  });
}

/** Codex's input, which already holds its cache reads and writes. */
function codexInput(input: unknown, window: unknown): Request | null {
  const tokens = count(input);
  return tokens === null ? null : { tokens: tokens || null, window: count(window) || null };
}

function codexRequest(params: Payload): Request | null {
  const usage = asRecord(params.tokenUsage);
  if (isEstimate(usage)) return null;
  return codexInput(asRecord(usage.last).inputTokens, usage.modelContextWindow);
}

/**
 * What names a Codex call: its thread and the thread's running total, which a call without counts
 * leaves as it was. It is the `usage_id` of a call the host counted.
 */
function codexCall(event: StoredEvent): string | null {
  if (event.event_type === 'usage') {
    const id = String(asRecord(event.payload).usage_id);
    return id.startsWith('codex:') ? id : null;
  }
  const notification = rawNotification(event);
  if (notification?.method !== 'thread/tokenUsage/updated') return null;
  const { threadId, tokenUsage } = asRecord(notification.params);
  const total = count(asRecord(asRecord(tokenUsage).total).totalTokens);
  return total === null ? null : `codex:${threadId}:${total}`;
}

/** The event an OpenCode or Kilo raw line holds, when its text has one of `markers`. */
function bridgeEvent(payload: Payload, ...markers: string[]): Payload {
  const { text } = payload;
  // Parsed only when it can match: most raw lines are pieces of an answer.
  if (payload.protocol != null || typeof text !== 'string') return {};
  return markers.some((marker) => text.includes(marker))
    ? asRecord(asParsedRecord(text).event)
    : {};
}

function rawRequest(event: StoredEvent, payload: Payload): Request | null {
  const notification = rawNotification(event);
  if (notification) {
    return notification.method === 'thread/tokenUsage/updated'
      ? codexRequest(asRecord(notification.params))
      : null;
  }
  const line = bridgeEvent(payload, 'step-finish');
  const part = asRecord(asRecord(line.properties).part);
  if (line.type !== 'message.part.updated' || part.type !== 'step-finish') return null;
  const tokens = asRecord(part.tokens);
  const cache = asRecord(tokens.cache);
  return splitInput(tokens.input, cache.read, cache.write);
}

function isDelegated(payload: Payload): boolean {
  return Boolean(payload.parent_tool_use_id || payload.agent_thread_id);
}

function requestOf(event: StoredEvent): Request | null {
  const payload = asRecord(event.payload);
  if (isDelegated(payload)) return null;
  if (CLAUDE_BLOCKS.has(event.event_type)) return claudeRequest(payload);
  if (event.event_type === 'usage') {
    // Codex's input already holds its cache; that of pi, OpenCode and Kilo does not.
    if (codexCall(event)) return codexInput(payload.input_tokens, payload.context_window);
    return splitInput(payload.input_tokens, payload.cache_read_tokens, payload.cache_write_tokens);
  }
  return event.event_type === 'raw' ? rawRequest(event, payload) : null;
}

/**
 * The size a Claude Code request reported only as its answer ended, for a request whose blocks are
 * held without one (`_claude_end` on the server).
 */
function lateRequest(events: readonly StoredEvent[], index: number): Request | null {
  const event = events[index];
  const payload = asRecord(event.payload);
  if (event.event_type !== 'usage' || !payload.usage_id || isDelegated(payload)) return null;
  const late = claudeRequest(payload);
  if (!late?.tokens) return null;
  const isUnsizedBlock = (held: StoredEvent) =>
    CLAUDE_BLOCKS.has(held.event_type) &&
    scopeOf(held) === scopeOf(event) &&
    asRecord(held.payload).usage_id === payload.usage_id &&
    requestOf(held)?.tokens === null;
  return events.slice(0, index).some(isUnsizedBlock) ? late : null;
}

/**
 * Whether Codex reports an earlier call again: on a rate-limit update, and as it resumes the
 * conversation. The host once stored Codex's estimate after compacting under the call's name too,
 * with an input of 0 and before it kept the window (`_codex_call` on the server).
 */
function isResent(events: readonly StoredEvent[], index: number): boolean {
  const event = events[index];
  const call = codexCall(event);
  if (call === null) return false;
  const tokens = requestOf(event)?.tokens;
  const isOldEstimate =
    !tokens && event.event_type === 'usage' && !asRecord(event.payload).context_window;
  return events
    .slice(0, index)
    .some(
      (held) => codexCall(held) === call && (isOldEstimate || requestOf(held)?.tokens === tokens),
    );
}

/** What can arrive while an answer streams without ending it. */
const BESIDE_AN_ANSWER = new Set(['raw', 'model_request', 'stage']);

/**
 * Whether the Claude Code answer whose block is at `index` still streams: only its own blocks, and
 * what can arrive beside them, follow. Its size may come with its end (`_streaming` on the server).
 */
function isStreaming(events: readonly StoredEvent[], index: number): boolean {
  const block = events[index];
  if (!CLAUDE_BLOCKS.has(block.event_type)) return false;
  const answer = asRecord(block.payload).usage_id;
  return events.slice(index + 1).every((event) => {
    const payload = asRecord(event.payload);
    if (BESIDE_AN_ANSWER.has(event.event_type) || isDelegated(payload)) return true;
    if (scopeOf(event) !== scopeOf(block)) return true;
    return CLAUDE_BLOCKS.has(event.event_type) && payload.usage_id === answer;
  });
}

function isCompaction(event: StoredEvent): boolean {
  const payload = asRecord(event.payload);
  if (isDelegated(payload)) return false;
  if (event.event_type === 'lifecycle') {
    return payload.phase === 'compact_boundary' && payload.completed !== false;
  }
  if (event.event_type !== 'raw') return false;
  const notification = rawNotification(event);
  if (!notification) return bridgeEvent(payload, 'session.compacted').type === 'session.compacted';
  const item = asRecord(asRecord(notification.params).item);
  return (
    notification.method === 'thread/compacted' ||
    (notification.method === 'item/completed' && item.type === 'contextCompaction')
  );
}

/** The tokens of a text from its counts, as the server estimates them (`chars_cjk_v1`). */
function estimate({ chars, ascii, cjk }: Payload): number | null {
  const [all, plain, wide] = [count(chars), count(ascii), count(cjk)];
  if (all === null || plain === null || wide === null) return null;
  return Math.ceil(plain / 4) + wide + Math.ceil(Math.max(0, all - plain - wide) / 2);
}

function measuredTools(prefix: unknown): MeasuredTools | null {
  const tools = asRecord(asRecord(prefix).tools);
  const tokens = estimate(tools);
  const offered = count(tools.count);
  return offered && tokens !== null ? { count: offered, tokens } : null;
}

/** The window of the attempt's own model, when its events reported one. */
function mainWindow(windows: Map<string, number>, model: string | null, snapshot: number | null) {
  if (windows.size === 0) return snapshot;
  if (model !== null && windows.has(model)) return windows.get(model) ?? null;
  return windows.size === 1 ? [...windows.values()][0] : null;
}

interface AttemptFacts {
  model: string | null;
  window: number | null;
  tools: MeasuredTools | null;
}

function attemptFacts(attempt: readonly StoredEvent[]): AttemptFacts {
  const windows = new Map<string, number>();
  let model: string | null = null;
  let snapshotWindow: number | null = null;
  let tools: MeasuredTools | null = null;
  for (const event of attempt) {
    const payload = asRecord(event.payload);
    for (const [name, size] of Object.entries(asRecord(payload.context_windows))) {
      const window = count(size);
      if (window) windows.set(name, window);
    }
    if (payload.phase === 'init' && typeof payload.model === 'string') model ??= payload.model;
    if (payload.phase === 'context_snapshot') {
      const snapshot = asRecord(payload.snapshot);
      const read = snapshot.status === 'ok' || snapshot.status === 'partial';
      snapshotWindow = (read && count(snapshot.context_window)) || snapshotWindow;
    }
    // The first that offers tools is the agent's own; later ones are a delegated agent's
    // (`main_prefix` on the server).
    if (payload.phase === 'request_prefix') tools ??= measuredTools(payload.prefix);
  }
  return { model, window: mainWindow(windows, model, snapshotWindow), tools };
}

/** The records `attemptFacts` reads, by attempt, in the order the attempts started. */
function factEvents(events: readonly StoredEvent[]): Map<string, StoredEvent[]> {
  const byAttempt = new Map<string, StoredEvent[]>();
  for (const event of events) {
    if (event.event_type !== 'lifecycle' && event.event_type !== 'error') continue;
    const key = scopeOf(event);
    const held = byAttempt.get(key);
    if (held) held.push(event);
    else byAttempt.set(key, [event]);
  }
  return byAttempt;
}

export type RunRow = Pick<AgentJobApi, 'id' | 'runtime' | 'model'>;

/** The agent and model an attempt ran, or null when either is unknown. */
function ranOn(jobId: string, reported: string | null, jobs: readonly RunRow[]): string | null {
  const row = jobs.find((job) => job.id === jobId);
  const model = reported || row?.model;
  return row?.runtime && model ? JSON.stringify([row.runtime, model]) : null;
}

/** The window the newest earlier attempt on the same agent and model reported. */
function earlierWindow(
  request: StoredEvent,
  model: string | null,
  byAttempt: Map<string, StoredEvent[]>,
  jobs: readonly RunRow[],
): number | null {
  const wanted = ranOn(jobIdOf(request), model, jobs);
  if (wanted === null) return null;
  const earlier = [...byAttempt.values()].filter(
    ([first]) => scopeOf(first) !== scopeOf(request) && first.id < request.id,
  );
  for (const attempt of earlier.reverse()) {
    const facts = attemptFacts(attempt);
    if (facts.window && ranOn(jobIdOf(attempt[0]), facts.model, jobs) === wanted) {
      return facts.window;
    }
  }
  return null;
}

/**
 * The conversation's latest finished request, or null. An attempt that has reported no window yet
 * takes the one its agent last reported here for the same model.
 */
export function readLatestRequest(
  events: readonly StoredEvent[],
  jobs: readonly RunRow[] = [],
): LatestRequest | null {
  let compactedAfter = false;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    const request = requestOf(event) ?? lateRequest(events, index);
    if (!request) {
      compactedAfter ||= isCompaction(event);
      continue;
    }
    if (isResent(events, index)) continue;
    if (request.tokens === null && isStreaming(events, index)) continue;
    const byAttempt = factEvents(events);
    const facts = attemptFacts(byAttempt.get(scopeOf(event)) ?? []);
    const own = request.window ?? facts.window;
    const window = own ?? earlierWindow(event, facts.model, byAttempt, jobs);
    return {
      tokens: request.tokens,
      window,
      windowFromEarlierRun: own === null && window !== null,
      compactedAfter,
      tools: facts.tools,
    };
  }
  return null;
}
