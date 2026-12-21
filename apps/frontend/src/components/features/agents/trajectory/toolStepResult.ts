// What a tool step's result reads as: its text without terminal escapes, the
// text the result viewers show, and the state a delegation call's reply is
// read in.

import type { Translator } from '@/lib/i18n/translate';

import type { recordedDelegationReply } from '../conversation/toolActivity';
import type { TrajectoryStep } from './trajectorySteps';

/** The state `recordedDelegationReply` reads a delegation call's result in. */
type DelegationResultState = NonNullable<
  Parameters<typeof recordedDelegationReply>[0]['resultState']
>;

// eslint-disable-next-line no-control-regex
const ANSI_PATTERN = /[\u001b\u009b][[()#;?]*(?:[0-9]{1,4}(?:;[0-9]{0,4})*)?[0-9A-ORZcf-nqry=><]/g;

/** Terminal colors are data, not instructions: drop the escapes, show the text. */
export function stripAnsi(text: string): { text: string; stripped: boolean } {
  if (!ANSI_PATTERN.test(text)) return { text, stripped: false };
  return { text: text.replace(ANSI_PATTERN, ''), stripped: true };
}

/**
 * The text a result viewer shows: the result's recorded text, or for a result
 * without text, a sentence saying the tool returned none when stored events
 * hold that result. Empty otherwise.
 */
export function resultEmptyText(step: TrajectoryStep, t: Translator): string {
  if (!step.result) return '';
  if (step.result.text) return step.result.text;
  return step.result.eventIds.length ? t('stepDetails.noOutput') : '';
}

/**
 * The state a delegation call's reply is read in: unknown when the records
 * disagree or the status is unknown, the step's own status while it waits or
 * after it was stopped or failed, and otherwise whether a result was recorded.
 */
export function delegationResultState(step: TrajectoryStep): DelegationResultState {
  return step.ambiguity || step.status === 'unknown'
    ? 'unknown'
    : step.status === 'cancelled' || step.status === 'waiting' || step.status === 'failed'
      ? step.status
      : step.result
        ? 'received'
        : 'not_recorded';
}
