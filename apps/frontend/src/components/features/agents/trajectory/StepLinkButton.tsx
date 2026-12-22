'use client';

import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import { CopyMark } from '@/components/ui/CopyFeedback';
import { useStepCopy } from './StepDetailParts';
import { stepLink } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';

const LINK_ICON = (
  <path
    strokeLinecap="round"
    strokeLinejoin="round"
    d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1"
  />
);

/** Copies this page's address with the step's fragment. */
export function StepLinkButton({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const { copied, press } = useStepCopy(() => stepLink(step), t('stepDetails.stepLink'));
  const label = t('stepDetails.copyLink');
  return (
    <Tooltip content={label}>
      <button
        type="button"
        onClick={() => void press()}
        aria-label={label}
        className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted ui-press hover:bg-gray-100 hover:text-gray-900 dark:hover:bg-white/10 dark:hover:text-gray-100"
      >
        <CopyMark copied={copied} icon={LINK_ICON} size="h-4 w-4" />
      </button>
    </Tooltip>
  );
}
