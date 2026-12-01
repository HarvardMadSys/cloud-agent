// Stored events to transcript rows. Job and thread event rows share this
// shape, so both adapters project them here.

import type { AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent } from '../types';
import { replyPreviewPiece } from '../trajectory/trajectoryProtocol';
import { ownerFailureMessage } from './jobState';
import { sandboxIncidentMessage } from './sandboxIncidentNotice';

export function asText(payload: Record<string, unknown> | null, ...keys: string[]): string {
  for (const key of keys) {
    const value = payload?.[key];
    if (typeof value === 'string' && value) return value;
  }
  return '';
}

function modelRetryMessage(payload: Record<string, unknown>): string {
  const delay = payload.retry_delay_ms;
  let message = 'Retrying model request';
  if (typeof delay === 'number' && Number.isFinite(delay) && delay >= 0) {
    message = delay === 0 ? 'Retrying now' : `Retrying in ${Math.ceil(delay / 1000)}s`;
  }
  const attempt = payload.attempt;
  if (typeof attempt === 'number' && Number.isInteger(attempt) && attempt > 0) {
    const maximum = payload.max_retries;
    message +=
      typeof maximum === 'number' && Number.isInteger(maximum) && maximum >= attempt
        ? ` (retry ${attempt} of ${maximum})`
        : ` (retry ${attempt})`;
  }
  const prefix = payload.error_status === 503 ? 'Provider temporarily unavailable. ' : '';
  return `${prefix}${message}.`;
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

function markedTruncated(payload: Record<string, unknown>): boolean {
  return payload.truncated === true || typeof payload.truncation_notice === 'string';
}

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

/** Map one stored event onto a UI row, or null when it has nothing to show. */
export function toDisplayEvent(event: AgentJobEventApi): AgentEvent | null {
  const payload = event.payload ?? {};
  const type = event.event_type;
  // Every mapped row carries the stored id, including the ones that borrow
  // their text from a payload: it is the only identity that survives folding,
  // and the Chat reading anchor is restored by row.
  const sourceEventId = event.id;
  // The delegated agent that produced this event: Claude's delegating call,
  // or the Codex thread a subagent runs in.
  const owner = asText(payload, 'parent_tool_use_id', 'agent_thread_id');

  // Recorded reasoning has its own row, separate from the assistant's output.
  if (type === 'thinking')
    return owner ? null : { kind: 'thinking', text: asText(payload, 'text'), sourceEventId };
  if (type === 'message') {
    // A delegated agent's answer belongs to its delegation's result, and is
    // separately inspectable in Trajectory. It is not the main reply.
    if (owner) return null;
    const previewId = asText(payload, 'preview_id');
    return {
      kind: 'message',
      text: asText(payload, 'text'),
      sourceEventId,
      ...(previewId ? { previewId } : {}),
    };
  }
  // A model call's token counts: read by the usage and stats views, never a
  // transcript row (it has no text, and each one counted as another step).
  if (type === 'usage') return null;
  // A message the owner sent into the running turn reads where it arrived,
  // between what the agent did before it and what it did after.
  if (type === 'user_message') {
    return { kind: 'user_message', text: asText(payload, 'text'), sourceEventId };
  }

  if (type === 'tool_use') {
    const name = asText(payload, 'name', 'tool') || 'Bash';
    const mcpServer = asText(payload, 'mcp_server');
    const exitCode = payload.exit_code;
    const output = toolOutput(payload);
    const outputIsError =
      (typeof exitCode === 'number' && exitCode !== 0) ||
      payload.status === 'failed' ||
      payload.is_error === true ||
      payload.native_tool_status === 'failed';
    return {
      kind: 'tool_use',
      tool: name,
      ...(mcpServer ? { mcpServer } : {}),
      id: asText(payload, 'id') || undefined,
      ...(Object.hasOwn(payload, 'input') ? { input: payload.input } : {}),
      ...(owner ? { parentToolUseId: owner } : {}),
      ...(payload.native_tool_status === 'completed' ? { resultState: 'received' as const } : {}),
      ...(payload.native_tool_status === 'cancelled' ? { resultState: 'cancelled' as const } : {}),
      ...(event.created_at ? { at: event.created_at } : {}),
      detail: asText(payload, 'detail', 'text') || commandText(payload.input) || 'Running tool',
      ...(output ? { output } : {}),
      ...(Object.hasOwn(payload, 'structured_output')
        ? { structuredOutput: payload.structured_output }
        : {}),
      ...(outputIsError ? { outputIsError: true } : {}),
      ...(output && markedTruncated(payload) ? { outputTruncated: true } : {}),
      sourceEventId,
    };
  }

  if (type === 'tool_result') {
    return {
      kind: 'tool_result',
      text:
        readableValue(payload.content) ||
        readableValue(payload.output) ||
        readableValue(payload.aggregated_output) ||
        asText(payload, 'text', 'detail'),
      toolUseId: asText(payload, 'tool_use_id') || undefined,
      ...(Object.hasOwn(payload, 'structured_output')
        ? { structuredOutput: payload.structured_output }
        : {}),
      ...(owner ? { parentToolUseId: owner } : {}),
      ...(payload.native_tool_status === 'cancelled' ? { cancelled: true } : {}),
      isError: payload.is_error === true,
      ...(markedTruncated(payload) ? { truncated: true } : {}),
      ...(event.created_at ? { at: event.created_at } : {}),
      sourceEventId,
    };
  }

  if (type === 'error') {
    // Older runs recorded a failed connection with only the host it named.
    // Say what happened without claiming a policy blocked it: the network is
    // open to the public internet, so a failure there is usually the target's.
    const host = asText(payload, 'host');
    if (host && !asText(payload, 'detail', 'text')) {
      return { kind: 'lifecycle', text: `Could not reach ${host}`, sourceEventId };
    }
    return {
      kind: 'lifecycle',
      text: ownerFailureMessage(asText(payload, 'detail', 'text') || 'An error occurred'),
      sourceEventId,
    };
  }

  if (type === 'attempt_superseded') {
    return { kind: 'lifecycle', text: 'attempt_superseded', sourceEventId };
  }
  if (type === 'lifecycle') {
    // A subagent finishing its own turn is not this conversation's milestone.
    if (owner) return null;
    const phase = asText(payload, 'phase', 'text') || 'lifecycle';
    if (phase === 'api_retry') {
      return { kind: 'lifecycle', text: modelRetryMessage(payload), sourceEventId };
    }
    // The runner reports whether it reused the tree; the milestone reads
    // differently depending on the answer, and only the runner can know it.
    if (phase === 'checked_out' && payload.reused === true) {
      return { kind: 'lifecycle', text: 'workspace_reused', sourceEventId };
    }
    // A temporary workspace cloned nothing: it starts from one empty commit.
    if (phase === 'checked_out' && payload.temporary === true) {
      return { kind: 'lifecycle', text: 'workspace_created', sourceEventId };
    }
    if (phase === 'rate_limit') {
      const info = payload.info;
      const status =
        info && typeof info === 'object' ? (info as Record<string, unknown>).status : null;
      if (status === 'rejected') {
        return { kind: 'lifecycle', text: 'Model usage limit reached', sourceEventId };
      }
      if (status === 'allowed_warning') {
        return { kind: 'lifecycle', text: 'Approaching model usage limit', sourceEventId };
      }
      return null;
    }
    if (phase === 'shared_tool_errors_observed') {
      return { kind: 'lifecycle', text: 'Some tools encountered errors', sourceEventId };
    }
    if (phase === 'sandbox_incident') {
      return { kind: 'lifecycle', text: sandboxIncidentMessage(payload), sourceEventId };
    }
    return Object.hasOwn(LIFECYCLE_LABELS, phase)
      ? { kind: 'lifecycle', text: phase, sourceEventId }
      : null;
  }
  if (type === 'raw') {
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

  // Diff is rendered from the retained workspace rather than a stream marker
  // that only says whether files changed.
  if (type === 'diff') return null;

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
  workspace_reused: 'Reusing this conversation\u2019s workspace',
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
 * `milestone: false` is the important half. A phase this build has never heard
 * of used to be title-cased and given a ✓ like a completed step, so a progress
 * counter the CLI happened to emit (`thinking_tokens`) read as 408 finished
 * milestones. An unrecognised phase is a diagnostic: shown, because dropping it
 * hides a real change in what the runtime reports, but never dressed up as
 * something the job accomplished.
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
