// What a step's stored records say: the interval and status of a call, the
// result that answered it, the block a message record carries, and the usage
// a native message recorded. Each reads only what the records hold.

import { asRecord, asText } from './payload';
import type {
  AssistantBlock,
  AssistantUsage,
  StepStatus,
  StepTiming,
  StoredEvent,
  ToolResultView,
  TurnContext,
} from './trajectorySteps';
import { jobIdOf } from './trajectoryStepIdentity';

const INPUT_KEYS = ['input_tokens', 'input_token_count', 'prompt_tokens'];
const OUTPUT_KEYS = ['output_tokens', 'output_token_count', 'completion_tokens'];
const CACHE_READ_KEYS = ['cache_read_input_tokens', 'cache_read_tokens', 'cached_tokens'];
const CACHE_WRITE_KEYS = ['cache_creation_input_tokens', 'cache_write_tokens'];
const REASONING_KEYS = ['reasoning_tokens', 'reasoning_output_tokens', 'reasoning'];
/** Only used when a runtime states the text share directly; never subtracted. */
const CONTENT_KEYS = ['content_tokens', 'text_tokens'];

const RESULT_TEXT_KEYS = ['content', 'output', 'aggregated_output', 'text'] as const;

/** First recorded finite, non-negative count among a runtime's spellings. */
function firstCount(record: Record<string, unknown>, keys: string[]): number | null {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'number' && Number.isFinite(value) && value >= 0) return value;
  }
  return null;
}

export function timingOf(
  call: StoredEvent | undefined,
  result: StoredEvent | undefined,
): StepTiming {
  if (!call) {
    return {
      source: result ? 'session_timestamps' : null,
      startedAt: null,
      finishedAt: result?.created_at ?? null,
      durationMs: null,
    };
  }
  if (!result) {
    return { source: null, startedAt: call.created_at ?? null, finishedAt: null, durationMs: null };
  }
  const started = call.created_at ? Date.parse(call.created_at) : NaN;
  const ended = result.created_at ? Date.parse(result.created_at) : NaN;
  // A negative span is a record we cannot read, not a zero-length call.
  const durationMs =
    Number.isFinite(started) && Number.isFinite(ended) && ended >= started ? ended - started : null;
  return {
    source: 'session_timestamps',
    startedAt: call.created_at ?? null,
    finishedAt: result.created_at ?? null,
    durationMs,
  };
}

/**
 * Whether a result says its call failed. A result the host recorded as skipped
 * (`native_tool_status: skipped`, such as Claude Code's answer to an edit that
 * would change nothing) is an error on the wire but no failure of the call.
 */
export function resultFailed(payload: Record<string, unknown>): boolean {
  return payload.is_error === true && payload.native_tool_status !== 'skipped';
}

export function statusOfTool(
  call: StoredEvent,
  result: StoredEvent | undefined,
  context: TurnContext,
): StepStatus {
  if (result) {
    const payload = asRecord(result.payload);
    if (payload.native_tool_status === 'cancelled') return 'cancelled';
    if (payload.native_tool_status === 'skipped') return 'skipped';
    const exitCode = payload.exit_code;
    const failed = payload.is_error === true || (typeof exitCode === 'number' && exitCode !== 0);
    return failed ? 'failed' : 'completed';
  }
  const nativeStatus = asRecord(call.payload).native_tool_status;
  if (nativeStatus === 'completed') return 'completed';
  if (nativeStatus === 'failed') return 'failed';
  if (nativeStatus === 'cancelled') return 'cancelled';
  // No result record. Only an attempt that is still running can still produce one.
  if (context.isAttemptActive(jobIdOf(call), call.attempt_id)) return 'waiting';
  return 'not_recorded';
}

export function blockOf(event: StoredEvent): AssistantBlock | null {
  const payload = asRecord(event.payload);
  if (event.event_type === 'thinking') {
    return { type: 'thinking', text: asText(payload.text) };
  }
  if (event.event_type === 'message') {
    return { type: 'text', text: asText(payload.text) };
  }
  return null;
}

export function resultTextOf(payload: Record<string, unknown>): string {
  for (const key of RESULT_TEXT_KEYS) {
    if (payload[key] !== undefined && payload[key] !== null) return asText(payload[key]);
  }
  return '';
}

export function resultView(events: StoredEvent[]): ToolResultView {
  const payload = asRecord(events[0].payload);
  const exitCode = payload.exit_code;
  return {
    text: resultTextOf(payload),
    isError:
      events.some((event) => resultFailed(asRecord(event.payload))) ||
      (typeof exitCode === 'number' && exitCode !== 0),
    exitCode: typeof exitCode === 'number' ? exitCode : null,
    eventIds: events.map((event) => event.id),
  };
}

export function usageOf(events: StoredEvent[]): AssistantUsage {
  const snapshots = events
    .filter((event) => asRecord(event.payload).usage_scope !== 'attempt')
    .sort((left, right) => right.seq - left.seq)
    .map((event) => {
      const payload = asRecord(event.payload);
      // pi reports a response's counters as a usage event whose payload is
      // the usage itself; the other runtimes nest it under `usage`.
      return event.event_type === 'usage' && payload.usage === undefined
        ? payload
        : asRecord(payload.usage);
    });
  const latestCount = (keys: string[]): number | null =>
    snapshots.map((usage) => firstCount(usage, keys)).find((count) => count !== null) ?? null;
  return {
    outputTokens: latestCount(OUTPUT_KEYS),
    inputTokens: latestCount(INPUT_KEYS),
    reasoningTokens: latestCount(REASONING_KEYS),
    contentTokens: latestCount(CONTENT_KEYS),
    cacheReadTokens: latestCount(CACHE_READ_KEYS),
    cacheWriteTokens: latestCount(CACHE_WRITE_KEYS),
  };
}
