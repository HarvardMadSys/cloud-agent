// A turn's rows in Chat, made of its spans. A row is made once for each state of its span, so one
// that nothing was said of since is the same object, and is not drawn again.

import type { AgentJobApi } from '@/lib/api/agents';
import { asRecord, sameValue } from '@/lib/record';
import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { isOver } from '@/lib/trajectory/trajectory';
import { callDuration } from '@/lib/trajectory/spans';
import type { AgentEvent, CallResult, ToolUseEvent } from '../types';
import { startsTask } from './backgroundCommands';
import { eventRow, lifecyclePhaseLabel, readableValue, resultOf } from './events';

/** What of a turn's row says how its calls came out. */
export type TurnState = Pick<AgentJobApi, 'state' | 'cancel_requested' | 'current_attempt_id'>;

/** What the rows of an attempt depend on beside their spans. */
interface Standing {
  attemptId: number;
  attemptNo: number;
  /** When a host claimed the attempt. */
  claimedAt: string | null;
  /** The attempt goes on, and so does a span that is open. */
  live: boolean;
  /** The owner asked it to stop. */
  asked: boolean;
  /** The owner's Stop ended it. One that came too late leaves a finished turn as it was. */
  stopped: boolean;
  underGoal: boolean;
}

/**
 * Whether the platform added the conversation's goal to the attempt's prompt, and with it the
 * request to end with a report (`prompt_injections.py`). Undefined until its start is known.
 */
export function runsUnderGoal({ spans }: AttemptLog): boolean | undefined {
  const started = spans.find((span) => span.kind === 'event' && span.name === 'started');
  const added = started?.data.context_injections;
  return started && Array.isArray(added) && added.some((one) => asRecord(one).producer === 'goal');
}

function standingOf(attempt: AttemptLog, turn?: TurnState): Standing {
  const asked = turn?.cancel_requested === true && turn.current_attempt_id === attempt.attempt_id;
  return {
    attemptId: attempt.attempt_id,
    attemptNo: attempt.attempt_no,
    claimedAt: attempt.started_at,
    live: !isOver(attempt) && (turn === undefined || turn.state === 'running'),
    asked,
    stopped: asked && turn.state !== 'succeeded',
    underGoal: runsUnderGoal(attempt) === true,
  };
}

/** The id of the row that a span is, or null for none. */
export function spanIdOf(attempt: Pick<AttemptLog, 'attempt_id'>, no: number): string {
  return `${attempt.attempt_id}:${no}`;
}

/**
 * Whether the model may still be writing a text. OpenCode and Kilo say at once that one was cut,
 * and end it only with the turn.
 */
export function isBeingWritten({ state, facts }: ToldSpan): boolean {
  return state === 'open' && facts.status === undefined;
}

function textRow(span: ToldSpan, { live, underGoal }: Standing): AgentEvent | null {
  const text = readableValue(span.output);
  if (!text.trim()) return null;
  return {
    kind: 'message',
    text,
    streaming: (live && isBeingWritten(span)) || undefined,
    underGoal: underGoal || undefined,
  };
}

/** Reasoning without words, as some runtimes tell it, is nothing to read. */
function thinkingRow({ output, facts }: ToldSpan): AgentEvent | null {
  const text = readableValue(output);
  return text.trim() ? { kind: 'thinking', text, summary: facts.summary } : null;
}

/**
 * A runtime's own word for a turn it was told to stop: OpenCode and Kilo's "Aborted", pi's
 * "Request was aborted", a CLI's `AbortError`.
 */
const RUNTIME_ABORT = /\babort(?:ed)?\b|aborterror/i;

function eventOrStop(span: ToldSpan, { stopped }: Standing): AgentEvent | null {
  const row = eventRow(span);
  if (!stopped || span.name !== 'error' || row?.kind !== 'lifecycle') return row;
  const reported = row.text.trim();
  return reported.length <= 80 && RUNTIME_ABORT.test(reported)
    ? { ...row, text: 'cancelled_by_owner' }
    : row;
}

/** Tools a runtime records by its own item type rather than a name. */
const RECORDED_TOOL_NAMES = new Map([['commandExecution', 'Shell']]);

function commandText(input: unknown): string {
  const { command, cmd } = asRecord(input);
  const words = command ?? cmd;
  if (typeof words === 'string') return words;
  if (Array.isArray(words) && words.every((part) => typeof part === 'string')) {
    return words.join(' ');
  }
  return readableValue(input);
}

function callResult(span: ToldSpan, live: boolean): CallResult {
  if (startsTask(span.data.structured_output)) return 'received';
  if (span.state === 'open') return live ? 'waiting' : 'not_recorded';
  return resultOf(span);
}

/** What is known of a call that returned. */
function returned(span: ToldSpan, resultState: CallResult): Partial<ToolUseEvent> {
  const { data, facts, output, state } = span;
  const words = readableValue(output);
  const started = startsTask(data.structured_output);
  // Work whose call returned at no known time stays open, and only its state says that it ended.
  const end = started ? (facts.status ?? (state === 'open' ? undefined : 'completed')) : undefined;
  return {
    output: words ? words.split('\n') : undefined,
    // Of a call that was stopped, only the runtime's notice of it is an error (`stopNotice.ts`).
    outputIsError:
      resultState === 'failed' ||
      (facts.status === 'cancelled' && data.is_error === true) ||
      undefined,
    outputTruncated: facts.output_truncated || undefined,
    structuredOutput: data.structured_output,
    exitCode: facts.exit_code,
    durationMs: callDuration(span) ?? undefined,
    backgroundEnd: end,
    backgroundMs: end ? (span.duration_ms ?? undefined) : undefined,
  };
}

/** The Codex thread of the subagent that did it. */
function threadOf({ data: { agent_thread_id: thread } }: ToldSpan): string | undefined {
  return typeof thread === 'string' ? thread : undefined;
}

function toolRow(span: ToldSpan, { attemptId, live, asked }: Standing): ToolUseEvent {
  const { agent, data, facts, input } = span;
  const name = span.name || 'Bash';
  const resultState = callResult(span, live);
  const unanswered = resultState === 'waiting' || resultState === 'not_recorded';
  const cut = resultState === 'cancelled' || resultState === 'not_recorded';
  return {
    kind: 'tool_use',
    tool: RECORDED_TOOL_NAMES.get(name) ?? name,
    mcpServer: facts.server,
    nativeKind: typeof data.kind === 'string' ? data.kind : undefined,
    input: input ?? undefined,
    detail: commandText(input) || 'Running tool',
    starter: agent === null ? undefined : spanIdOf({ attempt_id: attemptId }, agent),
    thread: threadOf(span),
    resultState,
    stoppedByOwner: (asked && cut) || undefined,
    at: span.started_at,
    ...(unanswered ? {} : returned(span, resultState)),
  };
}

const ROWS: Partial<
  Record<ToldSpan['kind'], (span: ToldSpan, standing: Standing) => AgentEvent | null>
> = {
  message: ({ input }) => ({ kind: 'user_message', text: readableValue(input) }),
  text: textRow,
  thinking: thinkingRow,
  tool: toolRow,
  event: eventOrStop,
};

const made = new WeakMap<object, { standing: string; row: AgentEvent | null }>();

/** How a span's attempt stands, and the same as the key of the rows made of it. */
type KeyedStanding = readonly [Standing, key: string];

const keyed = (standing: Standing): KeyedStanding => [standing, Object.values(standing).join()];

function rowOf(span: ToldSpan, [standing, key]: KeyedStanding): AgentEvent | null {
  // What a running call prints is not in its row. It is a new span with the same facts.
  const source = span.kind === 'tool' && span.state === 'open' ? span.facts : span;
  const known = made.get(source);
  if (known?.standing === key) return known.row;
  const next = ROWS[span.kind]?.(span, standing) ?? null;
  if (next) {
    next.attemptNo = standing.attemptNo;
    next.spanId = spanIdOf({ attempt_id: standing.attemptId }, span.no);
    if (next.kind === 'lifecycle') next.claimedAt = standing.claimedAt;
  }
  // How the turn stands changes few of its rows, and only those are drawn again.
  const row = known && sameValue(known.row, next) ? known.row : next;
  made.set(source, { standing: key, row });
  return row;
}

type RetryRow = Extract<AgentEvent, { kind: 'model_retry' }>;

const joinedRetries = new WeakMap<AgentEvent, RetryRow>();

/** Retries of one request are one changing status, which keeps the place of the first notice. */
function joinRetries(before: RetryRow, latest: RetryRow): RetryRow {
  const notices = (before.notices ?? 1) + 1;
  const known = joinedRetries.get(latest);
  if (known?.notices === notices && known.spanId === before.spanId) return known;
  const joined = { ...latest, notices, spanId: before.spanId };
  joinedRetries.set(latest, joined);
  return joined;
}

function add(rows: AgentEvent[], row: AgentEvent): void {
  const before = rows.at(-1);
  if (
    row.kind === 'model_retry' &&
    before?.kind === 'model_retry' &&
    before.attemptNo === row.attemptNo
  ) {
    rows[rows.length - 1] = joinRetries(before, row);
    return;
  }
  // The platform and the CLI can say the same thing back to back. Each attempt prepares a workspace
  // of its own.
  const repeats =
    row.kind === 'lifecycle' &&
    before?.kind === 'lifecycle' &&
    (before.attemptNo === row.attemptNo || row.text !== 'workspace_preparing') &&
    lifecyclePhaseLabel(before.text).text === lifecyclePhaseLabel(row.text).text;
  if (!repeats) rows.push(row);
}

function rowsWhere(
  attempts: readonly AttemptLog[],
  turn: TurnState | undefined,
  draws: (span: ToldSpan) => boolean,
): AgentEvent[] {
  const rows: AgentEvent[] = [];
  for (const attempt of attempts) {
    const standing = standingOf(attempt, turn);
    const own = keyed(standing);
    const over = keyed({ ...standing, live: false });
    // OpenCode and Kilo end a text only with the turn, so it goes on no longer than its answer.
    const ended = new Set<number>();
    for (const span of attempt.spans) {
      if (span.kind === 'answer' && !isBeingWritten(span)) ended.add(span.no);
      const hasEnded = span.kind === 'text' && ended.has(span.parent);
      const row = draws(span) ? rowOf(span, hasEnded ? over : own) : null;
      if (row) add(rows, row);
    }
  }
  return rows;
}

const rowsOfTurns = new WeakMap<readonly AttemptLog[], { turn: string; rows: AgentEvent[] }>();

/** The rows of a turn. What a subagent wrote is its call's to show, and its calls name that one. */
export function turnRows(attempts: readonly AttemptLog[], turn?: TurnState): AgentEvent[] {
  const key = turn ? [turn.state, turn.cancel_requested, turn.current_attempt_id].join() : '';
  const known = rowsOfTurns.get(attempts);
  if (known?.turn === key) return known.rows;
  const rows = rowsWhere(attempts, turn, (span) => span.agent === null || span.kind === 'tool');
  rowsOfTurns.set(attempts, { turn: key, rows });
  return rows;
}

const ownCalls = new WeakMap<ToolUseEvent, ToolUseEvent>();

/** A subagent's call in the list of its own rows, where no other call started it. */
function asOwnCall(row: ToolUseEvent): ToolUseEvent {
  const own = ownCalls.get(row) ?? { ...row, starter: undefined, thread: undefined };
  ownCalls.set(row, own);
  return own;
}

/**
 * What the subagent that a call of the attempt started did, as if it were the conversation.
 * `threads` are its own where one call started several, as Codex's can.
 */
export function subagentRows(
  attempt: AttemptLog,
  { call, threads }: { call: number; threads: readonly string[] },
  turn?: TurnState,
): AgentEvent[] {
  const isOf = (span: ToldSpan) => {
    // Codex can name a thread before the call that started it, or in a later turn than that call's.
    const thread = threadOf(span);
    return thread && threads.length > 0 ? threads.includes(thread) : span.agent === call;
  };
  return rowsWhere([attempt], turn, isOf).flatMap((row) => {
    if (row.kind === 'lifecycle') return [];
    return [row.kind === 'tool_use' ? asOwnCall(row) : row];
  });
}
