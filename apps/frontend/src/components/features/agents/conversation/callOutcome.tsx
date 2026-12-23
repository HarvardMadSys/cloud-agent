'use client';

// How a recorded call ended, in words. A received result is only received, so it is never said to
// have succeeded.

import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import type { ToolUseEvent } from '../types';

/** How a call ended, as its record says; never derived from its name or output. */
type CallOutcome =
  | 'received'
  | 'failed'
  | 'skipped'
  | 'waiting'
  | 'stopped'
  | 'cancelled'
  | 'not_recorded'
  | 'unknown';

function callOutcome(event: ToolUseEvent): CallOutcome {
  const state = event.resultState;
  if (state === 'unknown') return 'unknown';
  if (event.stoppedByOwner) return 'stopped';
  if (state === 'cancelled') return 'cancelled';
  if (state === 'skipped') return 'skipped';
  if (event.outputIsError || state === 'failed') return 'failed';
  if (state === 'not_recorded') return 'not_recorded';
  if (state === 'waiting') return 'waiting';
  if (state === 'received' || event.output !== undefined) return 'received';
  return 'not_recorded';
}

const OUTCOME_LABELS: Record<CallOutcome, TranslationKey> = {
  received: 'transcript.callReceived',
  failed: 'transcript.callFailed',
  skipped: 'transcript.callSkipped',
  waiting: 'transcript.callWaiting',
  cancelled: 'transcript.callCancelled',
  stopped: 'transcript.callStopped',
  not_recorded: 'transcript.callNotRecorded',
  unknown: 'transcript.callUnknown',
};

export function toolResultLabel(event: ToolUseEvent, t: Translator): string {
  return t(OUTCOME_LABELS[callOutcome(event)]);
}

export function callFailed(event: ToolUseEvent): boolean {
  return callOutcome(event) === 'failed';
}

/** A call's recorded duration, when it is a second or more. */
export function callDuration(event: ToolUseEvent): string | null {
  return event.durationMs !== undefined && event.durationMs >= 1000
    ? formatDuration(event.durationMs)
    : null;
}
