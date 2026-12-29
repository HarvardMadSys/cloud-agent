// What a running turn's agent does now, read from the spans of its live attempt.

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { callDuration, endOf } from '@/lib/trajectory/spans';
import { isOver } from '@/lib/trajectory/trajectory';
import { startsTask } from '../adapt/backgroundCommands';
import { readableValue } from '../adapt/events';
import { isBeingWritten, spanIdOf } from '../adapt/turnRows';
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
  /** The most recently started call still running. */
  call?: ToldSpan;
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

/** What says that the model is asked, beside its work. */
const ASKS = ['turn_started', 'init', 'api_retry', 'compaction_start'];
const asks = ({ kind, name }: ToldSpan) => kind === 'event' && ASKS.includes(name ?? '');

/** Whether it says that the sandbox is ready. */
const isReady = (span: ToldSpan) =>
  isEvent(span, 'workspace_ready') ||
  (isEvent(span, 'workspace_preparing') && span.state === 'done');

/** Whether the sandbox is ready or the agent has done something. */
const begins = (span: ToldSpan) =>
  isWork(span) || isReady(span) || (asks(span) && span.name !== 'compaction_start');

/** What the agent or one of its subagents wrote or called. */
function isWork({ kind }: ToldSpan): boolean {
  return kind === 'text' || kind === 'thinking' || kind === 'tool';
}

const isRunning = ({ kind, state, data }: ToldSpan) =>
  kind === 'tool' && state === 'open' && !startsTask(data.structured_output);

const timeOf = (span: ToldSpan) => Date.parse(span.started_at ?? '');

/** When a span was over. One that was told whole has a single moment. */
const overAt = (span: ToldSpan) => timeOf(span) + (callDuration(span) ?? 0);

/** When the calls began that have run without a break until now. */
function callingSince(spans: readonly ToldSpan[], running: ToldSpan): string | null {
  let first = running;
  for (const span of spans.toReversed()) {
    if (span.kind !== 'tool' || !(timeOf(span) < timeOf(first))) continue;
    if (isRunning(span) || overAt(span) > timeOf(first)) first = span;
  }
  return first.started_at;
}

/** Since when the model has been waited for: the last thing it wrote, or was given, was whole. */
function waitingSince(spans: readonly ToldSpan[]): string | null {
  const answers = new Map<number, ToldSpan>();
  let since = -Infinity;
  for (const span of spans) {
    if (span.kind === 'answer') answers.set(span.no, span);
    const isText = span.kind === 'text';
    if (!isText && span.kind !== 'tool' && !isEvent(span, 'compaction_start')) continue;
    // Of a text that nothing has ended yet, its answer says when it was whole.
    const over = isText && span.state === 'open' ? answers.get(span.parent) : span;
    if (over && overAt(over) > since) since = overAt(over);
  }
  return since === -Infinity ? null : new Date(since).toISOString();
}

/**
 * The text that an agent is at. OpenCode and Kilo end one long after what the same agent did next,
 * be it only that it asked the model again.
 */
function beingWritten(spans: readonly ToldSpan[]): ToldSpan | undefined {
  const wentOn = new Set<number | null>();
  return spans.findLast((span) => {
    if (wentOn.has(span.agent) || !(isWork(span) || isEvent(span, 'api_retry'))) return false;
    wentOn.add(span.agent);
    return span.kind === 'text' && isBeingWritten(span);
  });
}

/** What is waited for before the agent has done anything. */
function starting(spans: readonly ToldSpan[], runtime: string): Doing | undefined {
  let resident = false;
  let doing: Doing | undefined;
  for (const span of spans) {
    const since = endOf(span) ?? span.started_at;
    if (isEvent(span, 'started')) resident = span.data.resident_state === 'live';
    if (isReady(span)) {
      // A process still running from an earlier turn only takes the prompt.
      doing = { note: resident ? 'Waiting for first response' : 'Starting agent', since };
    }
    if (isEvent(span, 'subscription_sign_in_waiting')) {
      // The run's state says this wait, and the agent's start is timed from the sign-in.
      doing = span.state === 'done' ? { note: 'Starting agent', since } : undefined;
    }
    if (asks(span) && !isWaitedFor(span, doing, runtime)) {
      doing = { note: 'Waiting for first response', since };
    }
  }
  return doing;
}

/** Whether `doing` goes on after something said that the model is asked. */
function isWaitedFor({ name }: ToldSpan, doing: Doing | undefined, runtime: string): boolean {
  if (doing?.note === 'Starting agent') {
    return name === 'turn_started' && SELF_ANNOUNCING_RUNTIMES.has(runtime);
  }
  return doing !== undefined && name !== 'compaction_start';
}

function doingNow(spans: readonly ToldSpan[], runtime: string): Doing | undefined {
  // An error ends whatever went on before it.
  const recent = spans.slice(spans.findLastIndex((span) => isEvent(span, 'error')) + 1);
  const call = recent.findLast(isRunning);
  if (call) return { note: 'Running tool call', since: callingSince(recent, call), call };
  const last = recent.findLast((span) => isWork(span) || isEvent(span, 'compaction_start'));
  if (last?.state === 'open' && last.kind === 'event') {
    return { note: 'Summarizing the conversation', since: last.started_at };
  }
  const text = beingWritten(recent);
  if (text) return { note: 'Receiving LLM response', since: text.started_at };
  if (!spans.some(isWork)) return starting(recent, runtime);
  const goesOn = recent.find(isWork) ?? recent.find(asks);
  if (!goesOn) return undefined;
  return { note: 'Waiting for LLM response', since: waitingSince(recent) ?? goesOn.started_at };
}

const liveTools = new WeakMap<ToldSpan, LiveTool>();

function liveToolOf(span: ToldSpan, call: ToolUseEvent): LiveTool {
  const known = liveTools.get(span);
  if (known?.call === call) return known;
  const printed = toolKind(call) === 'command' ? readableValue(span.output) : '';
  const tool: LiveTool = span.facts.output_truncated
    ? { call, outputCut: true }
    : { call, output: printed.slice(-OUTPUT_TAIL_CHARS) || undefined };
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
  if (isOver(attempt) || spans.some(settles)) return { stage: 'settled' };
  const stage = spans.some(begins) ? 'agent' : 'setup';
  const doing = doingNow(spans, runtime);
  if (!doing) return { stage };
  const { note, since, call } = doing;
  const id = call && spanIdOf(attempt, call.no);
  const row = id && rows.findLast(({ spanId }) => spanId === id);
  return {
    stage,
    note,
    startedAt: since ?? undefined,
    tool: call && row && row.kind === 'tool_use' ? liveToolOf(call, row) : undefined,
  };
}
