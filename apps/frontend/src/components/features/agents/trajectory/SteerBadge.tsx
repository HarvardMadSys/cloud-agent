'use client';

import { useT } from '@/components/providers';
import type { TrajectoryStep } from './trajectorySteps';

/**
 * The mark of a message the owner sent into a running turn, on its row in the
 * Trajectory and on its bubble in Chat: the agent's step it arrived during, as
 * `numberSteps` numbers the turn's steps, or only "Steer" while that is not
 * known. Nothing for any other message.
 */
export function SteerBadge({ steer }: { steer: TrajectoryStep['steer'] }) {
  const t = useT();
  if (!steer) return null;
  const step = steer.duringStep;
  return (
    <span
      data-steer-badge
      title={
        step === null ? t('trajectory.steerTitle') : t('trajectory.steerDuringStepTitle', { step })
      }
      className="inline-flex shrink-0 items-center rounded bg-sky-50 px-1.5 text-[12px] font-medium text-sky-700 dark:bg-sky-500/10 dark:text-sky-400"
    >
      {step === null ? t('trajectory.steer') : t('trajectory.steerDuringStep', { step })}
    </span>
  );
}
