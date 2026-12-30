'use client';

// How a recorded call ended, in words. A received result is only received, so it is never said to
// have succeeded.

import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import type { CallResult, ToolUseEvent } from '../types';

const RESULT_LABELS: Record<CallResult, TranslationKey> = {
  received: 'transcript.callReceived',
  failed: 'transcript.callFailed',
  skipped: 'transcript.callSkipped',
  waiting: 'transcript.callWaiting',
  cancelled: 'transcript.callCancelled',
  not_recorded: 'transcript.callNotRecorded',
};

export function toolResultLabel(event: ToolUseEvent, t: Translator): string {
  return t(event.stoppedByOwner ? 'transcript.callStopped' : RESULT_LABELS[event.resultState]);
}

export function callFailed(event: ToolUseEvent): boolean {
  return event.resultState === 'failed';
}

/** A call's recorded duration, when it is a second or more. */
export function callDuration(event: ToolUseEvent): string | null {
  return event.durationMs !== undefined && event.durationMs >= 1000
    ? formatDuration(event.durationMs)
    : null;
}
