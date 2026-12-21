'use client';

import { useT } from '@/components/providers';
import type { TrajectoryStep } from './trajectorySteps';

/**
 * The mark of a message the owner sent into a running turn, on its row in the
 * Trajectory and on its bubble in Chat: the agent's step it arrived during, as
 * `numberSteps` numbers the turn's steps, or only "Steer" when that cannot be
 * known. Nothing for any other message.
 *
 * `shrinks`: the mark shares a one-line row with the message's text, so on a
 * narrow screen it gives up width to that text and ends in an ellipsis; its
 * title keeps the whole text. `pending`: the step is about to be known, so the
 * mark keeps its line but is not shown, and appears once, with its final text.
 */
export function SteerBadge({
  steer,
  shrinks = false,
  pending = false,
}: {
  steer: TrajectoryStep['steer'];
  shrinks?: boolean;
  pending?: boolean;
}) {
  const t = useT();
  if (!steer) return null;
  const step = steer.duringStep;
  return (
    <span
      data-steer-badge
      title={
        step === null ? t('trajectory.steerTitle') : t('trajectory.steerDuringStepTitle', { step })
      }
      className={`inline-block shrink-0 whitespace-nowrap rounded bg-sky-50 px-1.5 text-[12px] font-medium text-sky-700 dark:bg-sky-500/10 dark:text-sky-400 ${
        shrinks ? 'max-sm:min-w-0 max-sm:max-w-[40%] max-sm:shrink max-sm:truncate' : ''
      } ${pending ? 'invisible' : ''}`}
    >
      {step === null ? t('trajectory.steer') : t('trajectory.steerDuringStep', { step })}
    </span>
  );
}
