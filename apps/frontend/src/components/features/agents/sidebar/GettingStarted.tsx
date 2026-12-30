'use client';

import { useId, useState } from 'react';

import { useT } from '@/components/providers';
import { GitHubMark, PencilIcon } from '@/components/ui/icons';

import { useFirstRun, type FirstRunStep } from '@/components/features/agents/composer/firstRun';
import {
  ArrowIcon,
  GitHubStep,
  leavesForGitHub,
  SkipButton,
  StepAction,
  stepLabel,
  useSkip,
} from '@/components/features/agents/composer/GettingStartedSteps';

// One quiet row above Settings for someone who has at most one task: the next step of the app's
// first-run answer, and a way to put it away. It leaves the step to a page that says it itself.

const ROW =
  'ui-focus-ring group mt-2 flex min-h-10 w-full items-center gap-2.5 rounded-xl px-2 py-2 text-left text-[13px] font-medium text-foreground transition-colors hover:bg-surface-hover active:bg-border [@media(pointer:coarse)]:min-h-11';
// Under the step's label: past the row's padding, its icon and the gap after it.
const ROW_PANEL = 'pb-1 pl-[2.125rem] pr-2';

function StepIcon({ step }: { step: FirstRunStep['next'] }) {
  if (step === 'task') return <PencilIcon className="text-muted" />;
  if (step !== 'model') return <GitHubMark className="text-muted" />;
  // The Models settings entry's chip.
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4 shrink-0 text-muted"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M7 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM9.5 9.5h5v5h-5zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3" />
    </svg>
  );
}

export function GettingStarted() {
  const t = useT();
  const headingId = useId();
  const { step, onPage } = useFirstRun();
  const { skipButton, onSkip, note } = useSkip('shrink-0 px-3 pb-3');
  // Which GitHub step is open; another step coming next closes it.
  const [open, setOpen] = useState<FirstRunStep['next'] | null>(null);

  if (note) return note;
  if (!step || onPage) return null;

  const next = step.next;
  const summary = (
    <>
      <StepIcon step={next} />
      <span className="min-w-0 flex-1 truncate">
        {t(stepLabel({ id: next, enable: step.enable }))}
      </span>
    </>
  );

  return (
    <section aria-labelledby={headingId} className="shrink-0 px-3 pb-4 pt-3">
      <div className="flex items-center justify-between pl-2 pr-0.5 text-[12px] text-secondary">
        <h2 id={headingId} className="font-medium tracking-[0.04em]">
          {t('gettingStarted.title')}
        </h2>
        <span className="flex items-center gap-1">
          <span className="tabular-nums">
            {t('gettingStarted.progress', { done: step.done, total: step.total })}
          </span>
          <span aria-hidden="true">·</span>
          <SkipButton skipButton={skipButton} onSkip={onSkip} />
        </span>
      </div>
      <div aria-hidden="true" className="mx-2 mt-2 flex gap-1">
        {Array.from({ length: step.total }, (_, index) => (
          <span
            key={index}
            className={`h-[3px] flex-1 rounded-full ${
              index < step.done ? 'bg-accent/70' : 'bg-border'
            }`}
          />
        ))}
      </div>
      {leavesForGitHub(next) ? (
        <GitHubStep
          step={next}
          open={open === next}
          onToggle={() => setOpen((current) => (current === next ? null : next))}
          className={ROW}
          panelClassName={ROW_PANEL}
        >
          {summary}
        </GitHubStep>
      ) : (
        <StepAction step={next} className={ROW}>
          {() => (
            <>
              {summary}
              <ArrowIcon />
            </>
          )}
        </StepAction>
      )}
    </section>
  );
}
