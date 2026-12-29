// The latest finished request of the conversation's own agent, read from the trajectory the page
// already holds. The server reads the same request for the Context tab (`context_profile.py`), but
// derives a running attempt's whole profile each time. A window is only ever one an agent reported.

import type { AgentJobApi } from '@/lib/api/agents';
import { asRecord } from '@/lib/record';
import type { AttemptLog, ToldSpan, Trajectory } from '@/lib/api/agents/spans';
import { endOf } from '@/lib/trajectory/spans';
import { areWhole, isOver } from '@/lib/trajectory/trajectory';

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

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

/**
 * The answer to the attempt's latest request that said its size. A size of 0 means that the
 * endpoint reported none, unless the answer is still being written and may say it at its end.
 */
function latestAnswer(attempt: AttemptLog): ToldSpan | undefined {
  return attempt.spans.findLast(
    ({ kind, agent, state, facts }) =>
      kind === 'answer' &&
      agent === null &&
      facts.prompt_tokens !== undefined &&
      (facts.prompt_tokens > 0 || state !== 'open' || isOver(attempt)),
  );
}

/** Codex tells of a compaction by a notification of its own too. */
const COMPACTIONS = new Set(['compaction_start', 'compact_boundary', 'thread/compacted']);

/** Whether the conversation was compacted after `answer`, whose own request can be part of it. */
function compactedSince({ spans }: AttemptLog, answer: ToldSpan | undefined): boolean {
  const from = Date.parse(answer?.started_at ?? '');
  return spans.some(
    (span) =>
      COMPACTIONS.has(span.name ?? '') &&
      span.agent === null &&
      span.state === 'done' &&
      span.data.completed !== false &&
      (!answer || span.no > answer.no || Date.parse(endOf(span) ?? '') > from),
  );
}

/** The tokens of a text from its counts, as the server estimates them (`chars_cjk_v1`). */
function estimate({ chars, ascii, cjk }: Record<string, unknown>): number | null {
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

/** The window of the attempt's own model, when it reported one. */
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

function attemptFacts({ spans }: AttemptLog): AttemptFacts {
  const windows = new Map<string, number>();
  let model: string | null = null;
  let snapshotWindow: number | null = null;
  let tools: MeasuredTools | null = null;
  for (const { kind, name, data } of spans) {
    if (kind !== 'event') continue;
    for (const [named, size] of Object.entries(asRecord(data.context_windows))) {
      const window = count(size);
      if (window) windows.set(named, window);
    }
    if (name === 'init' && typeof data.model === 'string') model ??= data.model;
    if (name === 'context_snapshot') {
      const snapshot = asRecord(data.snapshot);
      const read = snapshot.status === 'ok' || snapshot.status === 'partial';
      snapshotWindow = (read && count(snapshot.context_window)) || snapshotWindow;
    }
    // The first that offers tools is the agent's own; later ones are a delegated agent's
    // (`main_prefix` on the server).
    if (name === 'request_prefix') tools ??= measuredTools(data.prefix);
  }
  return { model, window: mainWindow(windows, model, snapshotWindow), tools };
}

export type RunRow = Pick<AgentJobApi, 'id' | 'runtime' | 'model'>;

/** The agent and model an attempt ran, or null when either is unknown. */
function ranOn(
  { job_id: jobId }: AttemptLog,
  reported: string | null,
  jobs: readonly RunRow[],
): string | null {
  const row = jobs.find((job) => job.id === jobId);
  const model = reported || row?.model;
  return row?.runtime && model ? JSON.stringify([row.runtime, model]) : null;
}

/** The window that the newest of the `earlier` attempts on the same agent and model reported. */
function earlierWindow(
  attempt: AttemptLog,
  model: string | null,
  earlier: readonly AttemptLog[],
  jobs: readonly RunRow[],
): number | null {
  const wanted = ranOn(attempt, model, jobs);
  if (wanted === null) return null;
  for (const before of earlier.toReversed()) {
    const facts = attemptFacts(before);
    if (facts.window && ranOn(before, facts.model, jobs) === wanted) return facts.window;
  }
  return null;
}

/**
 * The conversation's latest finished request, or null. An attempt that has reported no window yet
 * takes the one its agent last reported here for the same model.
 */
export function readLatestRequest(
  trajectory: Trajectory,
  jobs: readonly RunRow[] = [],
): LatestRequest | null {
  const attempts = [...trajectory.values()].flat().sort((a, b) => a.attempt_id - b.attempt_id);
  const at = attempts.findLastIndex((attempt) => latestAnswer(attempt) !== undefined);
  const answer = at < 0 ? undefined : latestAnswer(attempts[at]);
  // What an attempt whose records are missing asked for since is not known.
  if (!answer || !areWhole(attempts.slice(at + 1))) return null;
  const facts = attemptFacts(attempts[at]);
  const own = answer.facts.context_window || facts.window;
  const window = own ?? earlierWindow(attempts[at], facts.model, attempts.slice(0, at), jobs);
  return {
    tokens: answer.facts.prompt_tokens || null,
    window,
    windowFromEarlierRun: own === null && window !== null,
    compactedAfter:
      compactedSince(attempts[at], answer) ||
      attempts.slice(at + 1).some((attempt) => compactedSince(attempt, undefined)),
    tools: facts.tools,
  };
}
