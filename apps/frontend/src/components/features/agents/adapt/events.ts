import type { AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent, ToolUseEvent } from '../types';
import { isTruncatedPayload } from '../trajectory/payload';
import { asRecord } from '@/lib/record';
import { replyPreviewPiece } from '../trajectory/trajectoryProtocol';
import { toolErrorCount } from '../trajectory/runOutcome';
import { isScriptFailureMessage, ownerFailureMessage } from './jobState';
import { sandboxIncidentMessage } from './sandboxIncidentNotice';

export function firstText(payload: Record<string, unknown> | null, ...keys: string[]): string {
  for (const key of keys) {
    const value = payload?.[key];
    if (typeof value === 'string' && value) return value;
  }
  return '';
}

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

/** A line a CLI prints about itself, such as Claude Code's `[ede_diagnostic] result_type=user`. */
const DIAGNOSTIC_LINE = /^\[[\w-]*diagnostic\]/i;

function recordedAt(event: AgentJobEventApi): { at?: string } {
  return event.created_at ? { at: event.created_at } : {};
}

function errorRow(text: string, sourceEventId: number): AgentEvent {
  // The host's count of failed calls (`runOutcome.ts`): each call already shows that it failed.
  if (toolErrorCount(text) !== null) {
    return { kind: 'lifecycle', text, diagnostic: true, sourceEventId };
  }
  const reasons = text.split('; ');
  const owned = reasons.filter((reason) => !DIAGNOSTIC_LINE.test(reason.trim()));
  if (owned.length === 0) return { kind: 'lifecycle', text, diagnostic: true, sourceEventId };
  return { kind: 'lifecycle', text: ownerFailureMessage(owned.join('; ')), sourceEventId };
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
  const input = asRecord(value);
  const command = input.command ?? input.cmd;
  if (typeof command === 'string') return command;
  if (Array.isArray(command) && command.every((part) => typeof part === 'string')) {
    return command.join(' ');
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
 * Kept with the stored object, so an unchanged row keeps its array across projections of a running
 * turn.
 */
const splitOutputs = new WeakMap<object, { text: string; lines: string[] }>();

export function linesOf(source: object, text: string): string[] {
  const kept = splitOutputs.get(source);
  if (kept?.text === text) return kept.lines;
  const lines = text.split('\n');
  splitOutputs.set(source, { text, lines });
  return lines;
}

interface RowSource {
  event: AgentJobEventApi;
  payload: Record<string, unknown>;
  sourceEventId: number;
  owner: string;
}

type RowBuilder = (source: RowSource) => AgentEvent | null;

export function toDisplayEvent(event: AgentJobEventApi): AgentEvent | null {
  const payload = event.payload ?? {};
  const build = ROW_BUILDERS.get(event.event_type);
  if (!build) return null;
  return build({
    event,
    payload,
    // The only identity that survives folding; the Chat reading anchor is restored by it.
    sourceEventId: event.id,
    // Claude's delegating call, or the Codex thread a subagent runs in.
    owner: firstText(payload, 'parent_tool_use_id', 'agent_thread_id'),
  });
}

const ROW_BUILDERS = new Map<string, RowBuilder>([
  ['thinking', thinkingRow],
  ['message', messageRow],
  ['user_message', userMessageRow],
  ['tool_use', toolUseRow],
  ['tool_result', toolResultRow],
  ['error', errorEventRow],
  ['attempt_superseded', attemptSupersededRow],
  ['lifecycle', lifecycleRow],
  ['raw', rawRow],
]);

function thinkingRow({ payload, owner, sourceEventId }: RowSource): AgentEvent | null {
  return owner ? null : { kind: 'thinking', text: firstText(payload, 'text'), sourceEventId };
}

function messageRow({ payload, owner, sourceEventId }: RowSource): AgentEvent | null {
  // A delegated agent's answer belongs to its delegation's result.
  if (owner) return null;
  const previewId = firstText(payload, 'preview_id');
  return {
    kind: 'message',
    text: firstText(payload, 'text'),
    sourceEventId,
    ...(previewId ? { previewId } : {}),
  };
}

function userMessageRow({ payload, sourceEventId }: RowSource): AgentEvent {
  return { kind: 'user_message', text: firstText(payload, 'text'), sourceEventId };
}

/** Tools a runtime records by its own item type rather than a name. */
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
    ...recordedAt(event),
    detail: firstText(payload, 'detail', 'text') || commandText(payload.input) || 'Running tool',
    ...toolOutputFields(payload),
    sourceEventId,
  };
}

function toolOutputFields(
  payload: Record<string, unknown>,
): Pick<ToolUseEvent, 'output' | 'structuredOutput' | 'outputIsError' | 'outputTruncated'> {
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
    // A skipped result, such as an edit with nothing to change, is an error on the wire, but the
    // call did not fail.
    ...(payload.native_tool_status === 'skipped' ? { skipped: true } : {}),
    isError: payload.is_error === true && payload.native_tool_status !== 'skipped',
    ...(isTruncatedPayload(payload) ? { truncated: true } : {}),
    ...recordedAt(event),
    sourceEventId,
  };
}

function errorEventRow({ payload, sourceEventId }: RowSource): AgentEvent {
  return errorRow(firstText(payload, 'detail', 'text') || 'An error occurred', sourceEventId);
}

function attemptSupersededRow({ sourceEventId }: RowSource): AgentEvent {
  return { kind: 'lifecycle', text: 'attempt_superseded', sourceEventId };
}

/**
 * Whether a run's `started` record says that the platform added the conversation's goal to its
 * prompt, and with it the request to end with a report (`prompt_injections.py`). Undefined for any
 * other record.
 */
export function startedUnderGoal({ event_type, payload }: AgentJobEventApi): boolean | undefined {
  if (event_type !== 'lifecycle' || payload?.phase !== 'started') return undefined;
  const added = payload.context_injections;
  return Array.isArray(added) && added.some((one) => asRecord(one).producer === 'goal');
}

function lifecycleRow({ event, payload, owner, sourceEventId }: RowSource): AgentEvent | null {
  // A subagent finishing its own turn is not this conversation's milestone.
  if (owner) return null;
  const phase = firstText(payload, 'phase', 'text') || 'lifecycle';
  if (phase === 'api_retry') return modelRetry(payload, event);
  const at = recordedAt(event);
  if (phase === 'checked_out' && payload.reused === true) {
    return { kind: 'lifecycle', text: 'workspace_reused', ...at, sourceEventId };
  }
  if (phase === 'checked_out' && payload.temporary === true) {
    return { kind: 'lifecycle', text: 'workspace_created', ...at, sourceEventId };
  }
  if (phase === 'rate_limit') return rateLimitRow(payload, sourceEventId);
  // The calls that failed say so themselves.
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

function rateLimitRow(payload: Record<string, unknown>, sourceEventId: number): AgentEvent | null {
  const { status } = asRecord(payload.info);
  if (status === 'rejected') {
    return { kind: 'lifecycle', text: 'Model usage limit reached', sourceEventId };
  }
  if (status === 'allowed_warning') {
    return { kind: 'lifecycle', text: 'Approaching model usage limit', sourceEventId };
  }
  return null;
}

function rawRow({ event, sourceEventId }: RowSource): AgentEvent | null {
  const piece = replyPreviewPiece(event);
  if (!piece) return null;
  const { text, previewId } = piece;
  return { kind: 'message', text, sourceEventId, previewId, streaming: true };
}

const LIFECYCLE_LABELS: Record<string, string> = {
  started: 'Run started',
  init: 'Agent ready',
  system: 'Agent ready',
  checked_out: 'Repository ready',
  workspace_reused: 'Reusing this task\u2019s workspace',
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
 * Render one lifecycle phase. An unrecognised phase is a diagnostic, not a milestone: a progress
 * counter given a tick would read as hundreds of finished steps.
 */
export function lifecyclePhaseLabel(value: string): { text: string; milestone: boolean } {
  // A script's output is shown as written, whatever words it holds.
  if (isScriptFailureMessage(value)) return { text: value, milestone: false };
  const phase = value.trim().toLowerCase();
  // Own entries only: the text can be the agent's own words, and `__proto__` must not find
  // Object.prototype's.
  if (Object.hasOwn(LIFECYCLE_LABELS, phase)) {
    return { text: LIFECYCLE_LABELS[phase], milestone: true };
  }
  if (phase.includes('superseded')) return { text: 'Run interrupted', milestone: true };
  return { text: value.replaceAll('_', ' '), milestone: false };
}
