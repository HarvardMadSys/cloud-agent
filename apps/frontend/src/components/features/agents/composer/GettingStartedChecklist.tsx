'use client';

import { useId } from 'react';

import { useT } from '@/components/providers';

import { useChecklistOnPage, useFirstRun } from '../firstRun';
import { GettingStartedStepList, SkipControl, useSkip } from '../GettingStartedSteps';

export function GettingStartedChecklist() {
  const t = useT();
  const headingId = useId();
  const { step, steps } = useFirstRun();
  const { skipButton, onSkip, note } = useSkip('mt-6');
  useChecklistOnPage(step !== null && steps !== null);

  if (note) return note;
  if (!step || !steps) return null;

  return (
    <section
      aria-labelledby={headingId}
      className="mt-6 rounded-xl border border-border bg-surface-raised px-3 pb-2 pt-2.5 shadow-xs"
    >
      <div className="flex items-center justify-between gap-2 pl-2 text-xs text-secondary">
        <h2 id={headingId} className="text-[13px] font-medium text-foreground">
          {t('gettingStarted.title')}
        </h2>
        <SkipControl done={step.done} total={step.total} skipButton={skipButton} onSkip={onSkip} />
      </div>
      <GettingStartedStepList
        steps={steps}
        className="mt-1 grid items-start gap-x-2 sm:grid-cols-2"
      />
    </section>
  );
}
