'use client';

// The execution overview above the step list: a one-line strip until the
// reader opens it, then the full card with its lanes and time breakdown. The
// choice is remembered (`overviewPreference`), so a reader who keeps it open
// finds it open on the next task.

import { useEffect, useId, useLayoutEffect, useRef, type ComponentProps, type Ref } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import { glideAround, settleIn } from '@/lib/glide';
import { UI_SHIFT_SM_PX } from '@/lib/motion';
import { ExecutionOverview } from './ExecutionOverview';
import { OverviewChevron, OverviewStrip } from './OverviewStrip';
import { useOverviewExpanded } from './overviewPreference';
import { TrajectoryTimeBreakdown } from './TrajectoryTimeBreakdown';

export function TrajectoryOverviewCard({
  jobs,
  stepCount,
  overview,
  onFold,
}: {
  jobs: AgentJobApi[];
  stepCount: number;
  overview: ComponentProps<typeof ExecutionOverview>;
  /** Told that the reader opens or folds the card, for the steps below to move with it. */
  onFold: () => void;
}) {
  const [expanded, setExpanded] = useOverviewExpanded();
  // The heading button of whichever of the two is shown.
  const headingRef = useRef<HTMLButtonElement | null>(null);
  const shell = useRef<HTMLDivElement>(null);
  const toggled = useRef(false);
  // The strip and the card take one place: the one that goes fades out in it
  // as the other fades in, and the toolbar and the steps below slide.
  const toggle = (next: boolean): void => {
    toggled.current = true;
    // The steps move row by row (`listMotion`): there can be thousands of them.
    glideAround(shell.current, {
      closing: [shell.current?.firstElementChild],
      within: shell.current?.closest('[data-trajectory-header]'),
    });
    onFold();
    setExpanded(next);
  };
  useLayoutEffect(() => {
    const shown = shell.current?.firstElementChild;
    if (toggled.current && shown instanceof HTMLElement) settleIn(shown, -UI_SHIFT_SM_PX);
  }, [expanded]);

  // The strip and the card each have their own heading button, so the one the
  // reader pressed is gone once it has worked: focus goes to the other.
  useEffect(() => {
    if (!toggled.current) return;
    toggled.current = false;
    // The list's header is always in view. Scrolled to where it is drawn on its way in,
    // the list would creep.
    headingRef.current?.focus({ preventScroll: true });
  }, [expanded]);

  return (
    <div ref={shell}>
      {expanded ? (
        <ExpandedCard
          jobs={jobs}
          stepCount={stepCount}
          overview={overview}
          headingRef={headingRef}
          onFold={() => toggle(false)}
        />
      ) : (
        <OverviewStrip
          jobs={jobs}
          model={overview.model}
          stepCount={stepCount}
          headingRef={headingRef}
          onOpen={() => toggle(true)}
        />
      )}
    </div>
  );
}

function ExpandedCard({
  jobs,
  stepCount,
  overview,
  headingRef,
  onFold,
}: {
  jobs: AgentJobApi[];
  stepCount: number;
  overview: ComponentProps<typeof ExecutionOverview>;
  headingRef: Ref<HTMLButtonElement>;
  onFold: () => void;
}) {
  const t = useT();
  const bodyId = useId();
  return (
    // At most 160px, so the step list below keeps its height: the body scrolls.
    <div className="flex max-h-40 flex-col overflow-hidden rounded-xl border border-border bg-surface">
      <div className="flex shrink-0 items-center justify-between gap-3 pl-1.5 pr-3 pt-1">
        <h2>
          <button
            ref={headingRef}
            type="button"
            aria-expanded={true}
            aria-controls={bodyId}
            onClick={onFold}
            title={t('trajectory.overviewFold')}
            className="ui-focus-ring flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[12px] font-medium text-foreground ui-press hover:bg-surface-hover"
          >
            <OverviewChevron open />
            {t('trajectory.overview')}
          </button>
        </h2>
        <span className="text-[12px] tabular-nums text-muted">
          {t(stepCount === 1 ? 'trajectory.steps.one' : 'trajectory.steps.other', {
            count: stepCount,
          })}
        </span>
      </div>
      <div id={bodyId} className="min-h-0 overflow-y-auto">
        <div className="px-4 pb-2 pt-1.5">
          <ExecutionOverview {...overview} />
        </div>
        <TrajectoryTimeBreakdown jobs={jobs} />
      </div>
    </div>
  );
}
