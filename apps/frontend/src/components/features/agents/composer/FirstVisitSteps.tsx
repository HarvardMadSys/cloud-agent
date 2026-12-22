'use client';

import { useT } from '@/components/providers';

/** For someone with no conversation yet: the three steps a task goes through. */
export function FirstVisitSteps() {
  const t = useT();
  return (
    <div className="mt-8 grid gap-3 sm:grid-cols-3">
      {(
        [
          ['composer.repository', 'composer.workflowRepository'],
          ['composer.agent', 'composer.workflowAgent'],
          ['composer.workflowReviewTitle', 'composer.workflowReview'],
        ] as const
      ).map(([title, description], index) => (
        <div key={title} className="ui-card flex gap-3 p-3.5">
          <span
            aria-hidden="true"
            className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[12px] font-semibold tabular-nums text-accent"
          >
            0{index + 1}
          </span>
          <div>
            <h2 className="text-[13px] font-medium text-foreground">{t(title)}</h2>
            <p className="mt-1 text-xs leading-relaxed text-secondary">{t(description)}</p>
          </div>
        </div>
      ))}
    </div>
  );
}
