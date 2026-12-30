// What an event of a run is in Chat: a milestone, a notice, an error, or nothing. What Chat leaves
// out, such as the bookkeeping of a runtime or of the platform, is in the Trajectory.

import { asRecord } from '@/lib/record';
import type { ToldSpan } from '@/lib/api/agents/spans';
import { endOf } from '@/lib/trajectory/spans';
import type { AgentEvent, CallResult } from '../types';
import { isScriptFailureMessage, ownerFailureMessage } from './jobState';
import { sandboxIncidentMessage, sandboxIncidentText } from './sandboxIncidentNotice';

type RetryRow = Extract<AgentEvent, { kind: 'model_retry' }>;

/** A value as its reader sees it: text as it is, and any other as indented JSON. */
export function readableValue(value: unknown): string {
  if (typeof value === 'string') return value;
  return value === null || value === undefined ? '' : JSON.stringify(value, null, 2);
}

/** How a call that is over came out. */
export function resultOf({ state, facts }: Pick<ToldSpan, 'state' | 'facts'>): CallResult {
  if (state === 'failed') return 'failed';
  if (state === 'stopped') return 'cancelled';
  return facts.status === 'skipped' ? 'skipped' : 'received';
}

const isCount = (value: unknown, least: number): value is number =>
  Number.isInteger(value) && (value as number) >= least;

function retryRow({ data, output, started_at: at }: ToldSpan): RetryRow {
  const { attempt, max_retries: limit, retry_delay_ms: delay } = data;
  const counted = isCount(attempt, 1);
  return {
    kind: 'model_retry',
    attempt: counted ? attempt : undefined,
    maxRetries: counted && isCount(limit, attempt) ? limit : undefined,
    delayMs: typeof delay === 'number' && delay >= 0 ? delay : undefined,
    unavailable: data.error_status === 503 || undefined,
    message: readableValue(output).trim() || undefined,
    at,
  };
}

/** A line a CLI prints about itself, such as Claude Code's `[ede_diagnostic] result_type=user`. */
const DIAGNOSTIC_LINE = /^\[[\w-]*diagnostic\]/i;

/** The host's count of failed calls. "N tool call(s) failed" is from older stored runs. */
const TOOL_ERROR_COUNT = /^(\d+) tool call(?:s|\(s\))? failed$/;

/** The number of failed calls an error record counts, or null for any other error. */
export function toolErrorCount(text: string): number | null {
  const match = TOOL_ERROR_COUNT.exec(text);
  return match ? Number(match[1]) : null;
}

function errorRow({ output }: ToldSpan): AgentEvent | null {
  const text = readableValue(output) || 'An error occurred';
  // Each call already shows that it failed.
  if (toolErrorCount(text) !== null) return null;
  const reasons = text.split('; ').filter((reason) => !DIAGNOSTIC_LINE.test(reason.trim()));
  return reasons.length === 0
    ? null
    : { kind: 'lifecycle', text: ownerFailureMessage(reasons.join('; ')) };
}

function milestone(text: string, { started_at: at }: ToldSpan): AgentEvent {
  return { kind: 'lifecycle', text, at };
}

const RATE_LIMITS = new Map<unknown, string>([
  ['rejected', 'Model usage limit reached'],
  ['allowed_warning', 'Approaching model usage limit'],
]);

function rateLimitRow({ data }: ToldSpan): AgentEvent | null {
  const text = RATE_LIMITS.get(asRecord(data.info).status);
  return text === undefined ? null : { kind: 'lifecycle', text };
}

function incidentRow({ data }: ToldSpan): AgentEvent {
  const message = sandboxIncidentMessage(data);
  return { kind: 'lifecycle', text: sandboxIncidentText(message), message };
}

const EVENT_ROWS = new Map<string, (span: ToldSpan) => AgentEvent | null>([
  ['error', errorRow],
  ['api_retry', retryRow],
  ['rate_limit', rateLimitRow],
  ['sandbox_incident', incidentRow],
  ['attempt_superseded', () => ({ kind: 'lifecycle', text: 'attempt_superseded' })],
  [
    'tool_result',
    (span) => ({
      kind: 'tool_result',
      text: readableValue(span.output),
      resultState: resultOf(span),
    }),
  ],
  [
    'checked_out',
    (span) =>
      milestone(
        span.data.reused === true
          ? 'workspace_reused'
          : span.data.temporary === true
            ? 'workspace_created'
            : 'checked_out',
        span,
      ),
  ],
  [
    'workspace_preparing',
    (span) => ({
      ...milestone('workspace_preparing', span),
      endedAt: span.state === 'open' ? undefined : (endOf(span) ?? span.started_at),
    }),
  ],
  // What it did is told once it has: until then the live status says that it goes on.
  [
    'compaction_start',
    (span) =>
      span.state === 'done'
        ? { kind: 'lifecycle', text: 'compact_boundary', at: endOf(span) }
        : null,
  ],
]);

const MILESTONES: Record<string, string> = {
  started: 'Run started',
  init: 'Agent ready',
  checked_out: 'Repository ready',
  workspace_reused: 'Reusing this task\u2019s workspace',
  workspace_created: 'Empty workspace ready',
  setup: 'Installing project dependencies',
  workspace_preparing: 'Preparing workspace',
  workspace_ready: 'Workspace ready',
  compact_boundary: 'Context compacted to keep going',
  summary_replaced:
    'This connection cannot read the chat\u2019s summary. The agent got shortened messages instead.',
  cancelled_by_owner: 'Stopped by you',
};

/** An event as Chat shows it, or null where Chat does not. */
export function eventRow(span: ToldSpan): AgentEvent | null {
  // Codex's own notifications have the names they came with.
  if ('notification' in span.data) return null;
  const name = span.name ?? '';
  const row = EVENT_ROWS.get(name);
  if (row) return row(span);
  return Object.hasOwn(MILESTONES, name) ? milestone(name, span) : null;
}

/** The words of a milestone, or of a line that is none: an error, or a script's output. */
export function lifecyclePhaseLabel(value: string): { text: string; milestone: boolean } {
  // A script's output is shown as written, whatever words it holds.
  if (isScriptFailureMessage(value)) return { text: value, milestone: false };
  const phase = value.trim().toLowerCase();
  // Own entries only: the text can be the agent's own words, and `__proto__` must not find
  // Object.prototype's.
  if (Object.hasOwn(MILESTONES, phase)) return { text: MILESTONES[phase], milestone: true };
  if (phase.includes('superseded')) return { text: 'Run interrupted', milestone: true };
  return { text: value.replaceAll('_', ' '), milestone: false };
}
