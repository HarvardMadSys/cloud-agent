'use client';

import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import { copyText } from './StepDetailParts';
import { stepLink } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';

/**
 * Copies this page's address with the step's fragment. Opening it selects the
 * step in the Trajectory tab, after the page has moved on to a newer run too.
 */
export function StepLinkButton({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const label = t('stepDetails.copyLink');
  return (
    <Tooltip content={label}>
      <button
        type="button"
        onClick={() => void copyText(stepLink(step), t('stepDetails.stepLink'), t)}
        aria-label={label}
        className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted transition-colors hover:bg-gray-100 hover:text-gray-900 dark:hover:bg-white/10 dark:hover:text-gray-100"
      >
        <svg
          aria-hidden="true"
          className="h-4 w-4"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={1.8}
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1"
          />
        </svg>
      </button>
    </Tooltip>
  );
}
