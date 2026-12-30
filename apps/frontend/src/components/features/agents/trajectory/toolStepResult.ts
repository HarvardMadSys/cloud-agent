import type { Translator } from '@/lib/i18n/translate';

import type { recordedDelegationReply } from '../conversation/toolActivity';
import type { TrajectoryStep } from './trajectorySteps';

/** The state `recordedDelegationReply` reads a delegation call's result in. */
type DelegationResultState = NonNullable<
  Parameters<typeof recordedDelegationReply>[0]['resultState']
>;

/** The text a result viewer shows; a sentence when the tool returned none. */
export function resultEmptyText({ result }: TrajectoryStep, t: Translator): string {
  return result ? result.text || t('stepDetails.noOutput') : '';
}

export function delegationResultState({ status, result }: TrajectoryStep): DelegationResultState {
  if (status === 'cancelled' || status === 'waiting' || status === 'failed') return status;
  return result ? 'received' : 'not_recorded';
}
