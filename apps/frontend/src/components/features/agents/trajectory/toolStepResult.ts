import type { Translator } from '@/lib/i18n/translate';

import type { recordedDelegationReply } from '../conversation/toolActivity';
import type { TrajectoryStep } from './trajectorySteps';

/** The state `recordedDelegationReply` reads a delegation call's result in. */
type DelegationResultState = NonNullable<
  Parameters<typeof recordedDelegationReply>[0]['resultState']
>;

// eslint-disable-next-line no-control-regex
const ANSI_PATTERN = /[\u001b\u009b][[()#;?]*(?:[0-9]{1,4}(?:;[0-9]{0,4})*)?[0-9A-ORZcf-nqry=><]/g;

export function stripAnsi(text: string): { text: string; stripped: boolean } {
  const plain = text.replace(ANSI_PATTERN, '');
  return { text: plain, stripped: plain !== text };
}

/** The text a result viewer shows; a sentence when the tool returned none. */
export function resultEmptyText(step: TrajectoryStep, t: Translator): string {
  if (!step.result) return '';
  if (step.result.text) return step.result.text;
  return step.result.eventIds.length ? t('stepDetails.noOutput') : '';
}

/** Unknown when the records disagree. */
export function delegationResultState(step: TrajectoryStep): DelegationResultState {
  return step.ambiguity || step.status === 'unknown'
    ? 'unknown'
    : step.status === 'cancelled' || step.status === 'waiting' || step.status === 'failed'
      ? step.status
      : step.result
        ? 'received'
        : 'not_recorded';
}
