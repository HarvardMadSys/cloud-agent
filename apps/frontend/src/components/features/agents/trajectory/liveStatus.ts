// What a running turn's agent does now, read from the spans of its live attempt.

import type { AgentJobApi } from '@/lib/api/agents';
import { callDuration, endOf, type AttemptLog, type ToldSpan } from '@/lib/trajectory/spans';
import { spanIdOf } from '../adapt/turnRows';
import { toolKind } from '../conversation/toolSummary';
import type { AgentEvent, ToolUseEvent } from '../types';

/** The notes this module infers; `LiveAgentStatus` says each in the reader's language. */
export type LiveNote =
  | 'Starting agent'
  | 'Waiting for first response'
  | 'Running tool call'
  | 'Waiting for LLM response'
  | 'Receiving LLM response'
  | 'Summarizing the conversation';

/** How much of a running call's output is kept. */
const OUTPUT_TAIL_CHARS = 2000;

export interface LiveTool {
  /** The call's row; `at` is when it started. */
  call: ToolUseEvent;
  /**
   * The end of what the call has printed so far, from a runtime that reports a command's output
   * while it runs (`REPORTS_OUTPUT`).
   */
  output?: string;
  /** The command has printed more than its records hold, so the newest output is not known. */
  outputCut?: boolean;
}

/** The runtimes that tell a command's output before it ends. */
export const REPORTS_OUTPUT: ReadonlySet<string> = new Set(['codex', 'opencode', 'kilo']);

/**
 * `settled`: the agent's turn is over (`SETTLING`) while the platform has yet to end the attempt.
 */
export type LiveStage = 'setup' | 'agent' | 'settled';

interface Doing {
  note: LiveNote;
  /** When it began, where that is known. */
  since: string | null;
}

export interface LiveStatus {
  stage: LiveStage;
  note?: LiveNote;
  startedAt?: string;
  /** While a call runs, the most recently started one still running. */
  tool?: LiveTool;
}

/**
 * The runtimes whose CLI has not said it started when `turn_started` is recorded, once the host
 * has handed over the prompt. Every other CLI answers a handshake before that; Claude Code records
 * `init` once it has read the prompt.
 */
const SELF_ANNOUNCING_RUNTIMES: ReadonlySet<string> = new Set(['claude-code']);

const SETTLING = new Set(['cancelled_by_owner', 'shared_workspace_settled', 'attempt_superseded']);

const isEvent = (span: ToldSpan, name: string) => span.kind === 'event' && span.name === name;

/**
 * Claude Code's `result` ends less than the turn while its background work goes on, and so does a
 * Codex subagent's own.
 */
function settles(span: ToldSpan): boolean {
  if (span.kind !== 'event') return false;
  if (span.name !== 'result') return SETTLING.has(span.name ?? '');
  return span.agent === null && span.data.settles_turn !== false;
}

/** Whether the sandbox is ready or the agent has done something. */
function begins(span: ToldSpan): boolean {
  if (isWork(span)) return true;
  if (isEvent(span, 'workspace_preparing')) return span.state === 'done';
  return ['workspace_ready', 'turn_started', 'init', 'api_retry'].some((name) =>
    isEvent(span, name),
  );
}

/** What the agent or one of its subagents wrote or called. */
function isWork({ kind }: ToldSpan): boolean {
  return kind === 'text' || kind === 'thinking' || kind === 'tool';
}

const isRunning = ({ kind, state, facts }: ToldSpan) =>
  kind === 'tool' && state === 'open' && facts.returned_ms === undefined;

const returnedAt = (call: ToldSpan) => endOf({ ...call, duration_ms: callDuration(call) });

/** When the calls began that have run without a break until now. */
function callingSince(spans: readonly ToldSpan[], running: ToldSpan): string | null {
  let since = running.started_at;
  for (const span of spans.toReversed()) {
    if (span.kind !== 'tool' || span.started_at === null || since === null) continue;
    const overlaps = isRunning(span) || Date.parse(returnedAt(span) ?? '') > Date.parse(since);
    if (overlaps && Date.parse(span.started_at) < Date.parse(since)) since = span.started_at;
  }
  return since;
}

/** Since when the model has been waited for: the last thing it wrote, or was given, was whole. */
function waitingSince(spans: readonly ToldSpan[]): string | null {
  const ends = spans.flatMap((span) => {
    if (span.kind === 'tool') return returnedAt(span) ?? [];
    return span.kind === 'text' || isEvent(span, 'compaction_start') ? (endOf(span) ?? []) : [];
  });
  return ends.reduce<string | null>(
    (latest, end) => (latest === null || Date.parse(end) > Date.parse(latest) ? end : latest),
    null,
  );
}

/** What is waited for before the agent has done anything. */
function starting(spans: readonly ToldSpan[], runtime: string): Doing | undefined {
  let resident = false;
  let doing: Doing | undefined;
  const now = (note: LiveNote, since: string | null) => {
    if (doing?.note !== note) doing = { note, since };
  };
  for (const span of spans) {
    if (span.kind !== 'event') continue;
    const { name, state, data, started_at: start } = span;
    if (name === 'started') resident = data.resident_state === 'live';
    else if (name === 'workspace_ready' || (name === 'workspace_preparing' && state === 'done')) {
      // A process still running from an earlier turn only takes the prompt.
      now(resident ? 'Waiting for first response' : 'Starting agent', endOf(span) ?? start);
    } else if (name === 'subscription_sign_in_waiting') {
      // The run's state says this wait, and the agent's start is timed from the sign-in.
      doing = undefined;
      if (state === 'done') now('Starting agent', endOf(span));
    } else if (name === 'init' || name === 'api_retry' || name === 'compaction_start') {
      now('Waiting for first response', endOf(span) ?? start);
    } else if (
      name === 'turn_started' &&
      !(doing?.note === 'Starting agent' && SELF_ANNOUNCING_RUNTIMES.has(runtime))
    ) {
      now('Waiting for first response', start);
    }
  }
  return doing;
}

function doingNow(spans: readonly ToldSpan[], runtime: string): Doing | undefined {
  // An error ends whatever went on before it.
  const recent = spans.slice(spans.findLastIndex((span) => isEvent(span, 'error')) + 1);
  const running = recent.findLast(isRunning);
  if (running) return { note: 'Running tool call', since: callingSince(recent, running) };
  const last = recent.findLast((span) => isWork(span) || isEvent(span, 'compaction_start'));
  if (last?.state === 'open' && last.kind === 'event') {
    return { note: 'Summarizing the conversation', since: last.started_at };
  }
  // OpenCode and Kilo end a text long after the calls that follow it.
  if (last?.state === 'open' && last.kind === 'text') {
    return { note: 'Receiving LLM response', since: last.started_at };
  }
  if (!spans.some(isWork)) return starting(recent, runtime);
  if (recent.length === 0) return undefined;
  const since = waitingSince(recent) ?? recent.find(isWork)?.started_at ?? null;
  return { note: 'Waiting for LLM response', since };
}

const liveTools = new WeakMap<ToldSpan, LiveTool>();

function liveToolOf(span: ToldSpan, call: ToolUseEvent): LiveTool {
  const known = liveTools.get(span);
  if (known?.call === call) return known;
  const printed = toolKind(call) === 'command' && typeof span.output === 'string';
  const tool: LiveTool = {
    call,
    ...(span.facts.output_truncated
      ? { outputCut: true }
      : printed
        ? { output: (span.output as string).slice(-OUTPUT_TAIL_CHARS) }
        : {}),
  };
  liveTools.set(span, tool);
  return tool;
}

/** What the attempt does now. `rows` are the turn's (`turnRows`). */
export function liveStatusOf(
  attempt: AttemptLog,
  { runtime }: Pick<AgentJobApi, 'runtime'>,
  rows: readonly AgentEvent[],
): LiveStatus {
  const { spans } = attempt;
  // Cancellation drains the runtime's stream: what comes late does not make a stopped turn active.
  if (spans.some(settles)) return { stage: 'settled' };
  const stage = spans.some(begins) ? 'agent' : 'setup';
  const doing = doingNow(spans, runtime);
  if (!doing) return { stage };
  const running = doing.note === 'Running tool call' ? spans.findLast(isRunning) : undefined;
  const id = running && spanIdOf(attempt, running.no);
  const call = id && rows.findLast((row) => row.spanId === id);
  return {
    stage,
    note: doing.note,
    startedAt: doing.since ?? undefined,
    tool: running && call && call.kind === 'tool_use' ? liveToolOf(running, call) : undefined,
  };
}
