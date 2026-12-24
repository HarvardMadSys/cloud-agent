// What a step's stored records say.

import { asText } from './payload';
import { asRecord } from '@/lib/record';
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

const OUTPUT_KEYS = ['output_tokens', 'output_token_count', 'completion_tokens'];
const REASONING_KEYS = ['reasoning_tokens', 'reasoning_output_tokens', 'reasoning'];
/** Only used when a runtime states the text share directly; never subtracted. */
const CONTENT_KEYS = ['content_tokens', 'text_tokens'];

/** A result's text, or that of a call projected with its own result (`collabCompletion`). */
const RESULT_TEXT_KEYS = ['content', 'output'] as const;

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
 * Whether a result says its call failed. A skipped result, such as Claude Code's answer to an edit
 * that would change nothing, is an error on the wire but no failure.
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
  // Only an attempt that is still running can still produce a result.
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
      // pi's usage event is the usage itself; the other runtimes nest it under `usage`.
      return event.event_type === 'usage' && payload.usage === undefined
        ? payload
        : asRecord(payload.usage);
    });
  const latestCount = (keys: string[]): number | null =>
    snapshots.map((usage) => firstCount(usage, keys)).find((count) => count !== null) ?? null;
  return {
    outputTokens: latestCount(OUTPUT_KEYS),
    reasoningTokens: latestCount(REASONING_KEYS),
    contentTokens: latestCount(CONTENT_KEYS),
  };
}
