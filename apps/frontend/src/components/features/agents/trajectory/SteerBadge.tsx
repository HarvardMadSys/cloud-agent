'use client';

import { useT } from '@/components/providers';
import { STEER_CHIP } from '@/design/colors/trajectory';
import type { TrajectoryStep } from './trajectorySteps';

/**
 * The mark of a message the owner sent into a running turn: the agent's step it arrived during, or
 * only "Steer" when that cannot be known. `shrinks`: on a narrow screen it gives up width to the
 * message's text beside it. `pending`: the step is about to be known, so the mark keeps its place
 * but is not shown. `inChat`: the mark says that the number is Trajectory's, since Chat counts the
 * steps of a turn in its own way.
 */
export function SteerBadge({
  steer,
  shrinks = false,
  pending = false,
  inChat = false,
}: {
  steer: TrajectoryStep['steer'];
  shrinks?: boolean;
  pending?: boolean;
  inChat?: boolean;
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
      className={`inline-block shrink-0 whitespace-nowrap rounded px-1.5 text-[12px] font-medium ${STEER_CHIP} ${
        shrinks ? 'max-sm:min-w-0 max-sm:max-w-[40%] max-sm:shrink max-sm:truncate' : ''
      } ${pending ? 'invisible' : ''}`}
    >
      {step === null
        ? t('trajectory.steer')
        : t(inChat ? 'trajectory.steerInChat' : 'trajectory.steerDuringStep', { step })}
    </span>
  );
}
