// Stored events to transcript rows. Job and thread event rows share this
// shape, so both adapters project them here.

import type { AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent } from '../types';
import { isTruncatedPayload } from '../trajectory/payload';
import { replyPreviewPiece } from '../trajectory/trajectoryProtocol';
import { toolErrorCount } from '../trajectory/runOutcome';
import { ownerFailureMessage } from './jobState';
import { sandboxIncidentMessage } from './sandboxIncidentNotice';

export function firstText(payload: Record<string, unknown> | null, ...keys: string[]): string {
  for (const key of keys) {
    const value = payload?.[key];
    if (typeof value === 'string' && value) return value;
  }
  return '';
}

/**
 * A provider retry notice, with only the numbers the CLI gave: a missing or
 * malformed delay or count is left out, never guessed.
 */
function modelRetry(
  payload: Record<string, unknown>,
  event: AgentJobEventApi,
): Extract<AgentEvent, { kind: 'model_retry' }> {
  const delay = payload.retry_delay_ms;
  const attempt = payload.attempt;
  const maximum = payload.max_retries;
  const counted = typeof attempt === 'number' && Number.isInteger(attempt) && attempt > 0;
  return {
    kind: 'model_retry',
    ...(counted ? { attempt } : {}),
    ...(counted && typeof maximum === 'number' && Number.isInteger(maximum) && maximum >= attempt
      ? { maxRetries: maximum }
      : {}),
    ...(typeof delay === 'number' && Number.isFinite(delay) && delay >= 0
      ? { delayMs: delay }
      : {}),
    ...(payload.error_status === 503 ? { unavailable: true } : {}),
    ...recordedAt(event),
    sourceEventId: event.id,
  };
}

/**
 * A line a CLI prints about itself, such as Claude Code's
 * `[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use`,
 * which it lists among an error result's reasons.
 */
const DIAGNOSTIC_LINE = /^\[[\w-]*diagnostic\]/i;

/** The event's time as a row's `at`, or nothing when it has none. */
function recordedAt(event: AgentJobEventApi): { at?: string } {
  return event.created_at ? { at: event.created_at } : {};
}

/** An error record as a transcript row: a diagnostic, or what the owner reads. */
function errorRow(text: string, sourceEventId: number): AgentEvent {
  // The host's count of failed calls (`runOutcome.ts`). Each call already shows
  // that it failed, and a run often recovers from them.
  if (toolErrorCount(text) !== null) {
    return { kind: 'lifecycle', text, diagnostic: true, sourceEventId };
  }
  const reasons = text.split('; ');
  const owned = reasons.filter((reason) => !DIAGNOSTIC_LINE.test(reason.trim()));
  if (owned.length === 0) return { kind: 'lifecycle', text, diagnostic: true, sourceEventId };
  // Kept with the row for the Detailed view, which lists diagnostics.
  const diagnostics = reasons.filter((reason) => DIAGNOSTIC_LINE.test(reason.trim()));
  return {
    kind: 'lifecycle',
    text: ownerFailureMessage(owned.join('; ')),
    ...(diagnostics.length ? { diagnosticReasons: diagnostics.join('; ') } : {}),
    sourceEventId,
  };
}

function readableValue(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || value === undefined) return '';
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function commandText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value && typeof value === 'object') {
    const input = value as Record<string, unknown>;
    const command = input.command ?? input.cmd;
    if (typeof command === 'string') return command;
    if (Array.isArray(command) && command.every((part) => typeof part === 'string')) {
      return command.join(' ');
    }
  }
  return readableValue(value);
}

/** Stands in for a paired result that carried no text; it is not the tool's output. */
export const EMPTY_TOOL_OUTPUT = 'Command completed with no output.';

function toolOutput(payload: Record<string, unknown>): string[] | undefined {
  const output =
    readableValue(payload.output) ||
    readableValue(payload.aggregated_output) ||
    readableValue(payload.stdout);
  return output ? linesOf(payload, output) : undefined;
}

/**
 * `text` split into lines, kept with the stored object it was read from.
 *
 * A running turn projects its events again for each one it streams. Splitting
 * each output anew made new arrays every time, so a row that had not changed
 * could not be told apart from one that had without reading every line.
 */
const splitOutputs = new WeakMap<object, { text: string; lines: string[] }>();

export function linesOf(source: object, text: string): string[] {
  const kept = splitOutputs.get(source);
  if (kept?.text === text) return kept.lines;
  const lines = text.split('\n');
  splitOutputs.set(source, { text, lines });
  return lines;
}

/** The stored event a row comes from, with what every row builder reads from it. */
interface RowSource {
  event: AgentJobEventApi;
  payload: Record<string, unknown>;
  sourceEventId: number;
  owner: string;
}

type RowBuilder = (source: RowSource) => AgentEvent | null;

/** Map one stored event onto a UI row, or null when it has nothing to show. */
export function toDisplayEvent(event: AgentJobEventApi): AgentEvent | null {
  const payload = event.payload ?? {};
  const build = ROW_BUILDERS.get(event.event_type);
  if (!build) return null;
  return build({
    event,
    payload,
    // Every mapped row carries the stored id, including the ones that borrow
    // their text from a payload: it is the only identity that survives folding,
    // and the Chat reading anchor is restored by row.
    sourceEventId: event.id,
    // The delegated agent that produced this event: Claude's delegating call,
    // or the Codex thread a subagent runs in.
    owner: firstText(payload, 'parent_tool_use_id', 'agent_thread_id'),
  });
}

/** Each event type's row builder. A type with no entry has nothing to show. */
const ROW_BUILDERS = new Map<string, RowBuilder>([
  ['thinking', thinkingRow],
  ['message', messageRow],
  // A model call's token counts: read by the usage and stats views, never a
  // transcript row (it has no text, and each one counted as another step).
  ['usage', noRow],
  ['user_message', userMessageRow],
  ['tool_use', toolUseRow],
  ['tool_result', toolResultRow],
  ['error', errorEventRow],
  ['attempt_superseded', attemptSupersededRow],
  ['lifecycle', lifecycleRow],
  ['raw', rawRow],
  // Diff is rendered from the retained workspace rather than a stream marker
  // that only says whether files changed.
  ['diff', noRow],
]);

/** Recorded reasoning has its own row, separate from the assistant's output. */
function thinkingRow({ payload, owner, sourceEventId }: RowSource): AgentEvent | null {
  return owner ? null : { kind: 'thinking', text: firstText(payload, 'text'), sourceEventId };
}

function messageRow({ payload, owner, sourceEventId }: RowSource): AgentEvent | null {
  // A delegated agent's answer belongs to its delegation's result, and is
  // separately inspectable in Trajectory. It is not the main reply.
  if (owner) return null;
  const previewId = firstText(payload, 'preview_id');
  return {
    kind: 'message',
    text: firstText(payload, 'text'),
    sourceEventId,
    ...(previewId ? { previewId } : {}),
  };
}

/** For an event type that is never a transcript row. */
function noRow(): null {
  return null;
}

/**
 * A message the owner sent into the running turn reads where it arrived,
 * between what the agent did before it and what it did after.
 */
function userMessageRow({ payload, sourceEventId }: RowSource): AgentEvent {
  return { kind: 'user_message', text: firstText(payload, 'text'), sourceEventId };
}

/**
 * Tools a runtime records by its own item type rather than a name, by the
 * name the transcript gives them. Codex records a shell command as
 * `commandExecution`; Trajectory calls it Shell too.
 */
const RECORDED_TOOL_NAMES: Record<string, string> = { commandExecution: 'Shell' };

function toolUseRow({ event, payload, owner, sourceEventId }: RowSource): AgentEvent {
  const recorded = firstText(payload, 'name', 'tool');
  const name = Object.hasOwn(RECORDED_TOOL_NAMES, recorded)
    ? RECORDED_TOOL_NAMES[recorded]
    : recorded || 'Bash';
  const mcpServer = firstText(payload, 'mcp_server');
  const nativeKind = firstText(payload, 'kind');
  return {
    kind: 'tool_use',
    tool: name,
    ...(mcpServer ? { mcpServer } : {}),
    ...(nativeKind ? { nativeKind } : {}),
    id: firstText(payload, 'id') || undefined,
    ...(Object.hasOwn(payload, 'input') ? { input: payload.input } : {}),
    ...(owner ? { parentToolUseId: owner } : {}),
    ...(payload.native_tool_status === 'completed' ? { resultState: 'received' as const } : {}),
    ...(payload.native_tool_status === 'cancelled' ? { resultState: 'cancelled' as const } : {}),
    ...(event.created_at ? { at: event.created_at } : {}),
    detail: firstText(payload, 'detail', 'text') || commandText(payload.input) || 'Running tool',
    ...toolOutputFields(payload),
    sourceEventId,
  };
}

type ToolUseRow = Extract<AgentEvent, { kind: 'tool_use' }>;

/** What a tool call printed, and whether it failed, as fields of its row. */
function toolOutputFields(
  payload: Record<string, unknown>,
): Pick<ToolUseRow, 'output' | 'structuredOutput' | 'outputIsError' | 'outputTruncated'> {
  const exitCode = payload.exit_code;
  const output = toolOutput(payload);
  const outputIsError =
    (typeof exitCode === 'number' && exitCode !== 0) ||
    payload.status === 'failed' ||
    payload.is_error === true ||
    payload.native_tool_status === 'failed';
  return {
    ...(output ? { output } : {}),
    ...(Object.hasOwn(payload, 'structured_output')
      ? { structuredOutput: payload.structured_output }
      : {}),
    ...(outputIsError ? { outputIsError: true } : {}),
    ...(output && isTruncatedPayload(payload) ? { outputTruncated: true } : {}),
  };
}

function toolResultRow({ event, payload, owner, sourceEventId }: RowSource): AgentEvent {
  return {
    kind: 'tool_result',
    text:
      readableValue(payload.content) ||
      readableValue(payload.output) ||
      readableValue(payload.aggregated_output) ||
      firstText(payload, 'text', 'detail'),
    toolUseId: firstText(payload, 'tool_use_id') || undefined,
    ...(Object.hasOwn(payload, 'structured_output')
      ? { structuredOutput: payload.structured_output }
      : {}),
    ...(typeof payload.exit_code === 'number' ? { exitCode: payload.exit_code } : {}),
    ...(owner ? { parentToolUseId: owner } : {}),
    ...(payload.native_tool_status === 'cancelled' ? { cancelled: true } : {}),
    // A skipped result, such as an edit that had nothing to change, is an
    // error on the wire, but the call did not fail.
    ...(payload.native_tool_status === 'skipped' ? { skipped: true } : {}),
    isError: payload.is_error === true && payload.native_tool_status !== 'skipped',
    ...(isTruncatedPayload(payload) ? { truncated: true } : {}),
    ...(event.created_at ? { at: event.created_at } : {}),
    sourceEventId,
  };
}

function errorEventRow({ payload, sourceEventId }: RowSource): AgentEvent {
  return errorRow(firstText(payload, 'detail', 'text') || 'An error occurred', sourceEventId);
}

function attemptSupersededRow({ sourceEventId }: RowSource): AgentEvent {
  return { kind: 'lifecycle', text: 'attempt_superseded', sourceEventId };
}

function lifecycleRow({ event, payload, owner, sourceEventId }: RowSource): AgentEvent | null {
  // A subagent finishing its own turn is not this conversation's milestone.
  if (owner) return null;
  const phase = firstText(payload, 'phase', 'text') || 'lifecycle';
  if (phase === 'api_retry') return modelRetry(payload, event);
  // When it happened, so the sandbox setup row can say how long it took.
  const at = recordedAt(event);
  // The runner reports whether it reused the tree; the milestone reads
  // differently depending on the answer, and only the runner can know it.
  if (phase === 'checked_out' && payload.reused === true) {
    return { kind: 'lifecycle', text: 'workspace_reused', ...at, sourceEventId };
  }
  // A temporary workspace cloned nothing: it starts from one empty commit.
  if (phase === 'checked_out' && payload.temporary === true) {
    return { kind: 'lifecycle', text: 'workspace_created', ...at, sourceEventId };
  }
  if (phase === 'rate_limit') return rateLimitRow(payload, sourceEventId);
  // The calls that failed say so themselves, and the turn went on.
  if (phase === 'shared_tool_errors_observed') {
    return {
      kind: 'lifecycle',
      text: 'Some tools encountered errors',
      diagnostic: true,
      sourceEventId,
    };
  }
  if (phase === 'sandbox_incident') {
    return { kind: 'lifecycle', text: sandboxIncidentMessage(payload), sourceEventId };
  }
  return Object.hasOwn(LIFECYCLE_LABELS, phase)
    ? { kind: 'lifecycle', text: phase, ...at, sourceEventId }
    : null;
}

/** A model usage limit that was reached or is near; nothing for any other status. */
function rateLimitRow(payload: Record<string, unknown>, sourceEventId: number): AgentEvent | null {
  const info = payload.info;
  const status = info && typeof info === 'object' ? (info as Record<string, unknown>).status : null;
  if (status === 'rejected') {
    return { kind: 'lifecycle', text: 'Model usage limit reached', sourceEventId };
  }
  if (status === 'allowed_warning') {
    return { kind: 'lifecycle', text: 'Approaching model usage limit', sourceEventId };
  }
  return null;
}

function rawRow({ event, sourceEventId }: RowSource): AgentEvent | null {
  // An answer while it is being written: shown, then replaced by the
  // complete message (see `displayEvents`).
  const piece = replyPreviewPiece(event);
  if (piece) {
    return {
      kind: 'message',
      text: piece.text,
      sourceEventId,
      previewId: piece.previewId,
      streaming: true,
    };
  }
  // Other raw records are unclassified runtime protocol data. They remain
  // available through the events API, but are not terminal commands or output.
  return null;
}

const LIFECYCLE_LABELS: Record<string, string> = {
  // Three phases used to share one label, so the platform starting a turn and
  // the agent announcing itself rendered as the same ticked step, twice. They
  // are different milestones and now say so — the back-to-back collapse below
  // only ever hid the pair when nothing came between them, which on a resident
  // turn it does.
  started: 'Run started',
  init: 'Agent ready',
  system: 'Agent ready',
  checked_out: 'Repository ready',
  // A resident turn skipped the clone: the tree is the one this conversation
  // has been building. Saying "repository ready" either way told the owner
  // their thread had been rebuilt when it had not.
  workspace_reused: 'Reusing this task\u2019s workspace',
  // No repository: nothing was cloned, and the tree starts empty.
  workspace_created: 'Empty workspace ready',
  context_restored: 'Previous work restored',
  setup: 'Installing project dependencies',
  workspace_preparing: 'Preparing workspace',
  workspace_ready: 'Workspace ready',
  workspace_finalizing: 'Saving workspace changes',
  compact_boundary: 'Context compacted to keep going',
  result: 'Agent finished',
  publishing: 'Opening draft pull request',
  published: 'Draft pull request ready',
  shared_snapshot_publishing: 'Opening draft pull request',
  shared_snapshot_published: 'Draft pull request ready',
  cancelled_by_owner: 'Stopped by you',
};

/**
 * Render one lifecycle phase, and say whether it is a milestone.
 *
 * `milestone: false` is the important half. An unrecognised phase is a
 * diagnostic: shown, because dropping it hides a real change in what the
 * runtime reports, but never dressed up as something the job accomplished.
 * Given a ✓, a progress counter a runtime emits many times a turn would read
 * as hundreds of finished milestones.
 */
export function lifecyclePhaseLabel(value: string): { text: string; milestone: boolean } {
  const phase = value.trim().toLowerCase();
  // Own entries only: the text can be the agent's own words, and `__proto__`
  // must not find Object.prototype's.
  const known = Object.hasOwn(LIFECYCLE_LABELS, phase) ? LIFECYCLE_LABELS[phase] : undefined;
  if (known) return { text: known, milestone: true };
  if (phase.includes('superseded')) {
    return { text: 'Run interrupted', milestone: true };
  }
  return { text: value.replaceAll('_', ' '), milestone: false };
}
