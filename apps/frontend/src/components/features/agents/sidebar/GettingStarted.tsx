'use client';

import { useId, useState } from 'react';

import { useT } from '@/components/providers';

import { useFirstRun, type FirstRunStep } from '../firstRun';
import {
  ArrowIcon,
  GitHubStep,
  leavesForGitHub,
  SkipControl,
  StepAction,
  stepLabel,
  useSkip,
} from '../GettingStartedSteps';

// One quiet row above Settings for someone who has not started a task yet:
// the next thing to do, how far along they are, and a way to put it away.
//
// It decides nothing: which step is next comes from the app's first-run answer
// (see firstRun.tsx). Each step goes to the screen that does it, the Models
// settings or the new-task box; a GitHub step first opens to say what GitHub
// will be asked, with the button that goes there. Skip is undone here for a few
// seconds, and from Settings after that. On the new-task page, the checklist
// under the box lists every step, and the row leaves the next one to it.

const ROW =
  'ui-focus-ring group mt-2 flex min-h-10 w-full items-center gap-2.5 rounded-xl px-2 py-2 text-left text-[13px] font-medium text-foreground transition-colors hover:bg-surface-hover active:bg-border [@media(pointer:coarse)]:min-h-11';
// Under the step's label: past the row's padding, its icon and the gap after it.
const ROW_PANEL = 'pb-1 pl-[2.125rem] pr-2';

function StepIcon({ step }: { step: FirstRunStep['next'] }) {
  if (step === 'model') {
    // The Models settings entry's chip.
    return (
      <svg
        aria-hidden="true"
        className="h-4 w-4 shrink-0 text-muted"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          d="M7 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM9.5 9.5h5v5h-5zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"
        />
      </svg>
    );
  }
  if (step === 'task') {
    return (
      <svg
        aria-hidden="true"
        className="h-4 w-4 shrink-0 text-muted"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          d="M16.86 4.49a1.5 1.5 0 0 1 2.12 0l.53.53a1.5 1.5 0 0 1 0 2.12L8.53 18.12 4 19.5l1.38-4.53L16.86 4.49Z"
        />
      </svg>
    );
  }
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4 shrink-0 text-muted"
      viewBox="0 0 16 16"
      fill="currentColor"
    >
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

export function GettingStarted() {
  const t = useT();
  const headingId = useId();
  const { step, listed } = useFirstRun();
  const { skipButton, onSkip, note } = useSkip('shrink-0 px-3 pb-3');
  // Which GitHub step is open; another step coming next closes it.
  const [open, setOpen] = useState<FirstRunStep['next'] | null>(null);

  if (note) return note;
  if (!step || listed) return null;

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
        <SkipControl done={step.done} total={step.total} skipButton={skipButton} onSkip={onSkip} />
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
