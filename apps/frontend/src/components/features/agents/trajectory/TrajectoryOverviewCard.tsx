'use client';

// The execution overview above the step list: a one-line strip until the
// reader opens it, then the full card with its lanes and time breakdown. The
// choice is remembered (`overviewPreference`), so a reader who keeps it open
// finds it open on the next task.

import { useEffect, useId, useRef, type ComponentProps, type Ref } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import { ExecutionOverview } from './ExecutionOverview';
import { OverviewChevron, OverviewStrip } from './OverviewStrip';
import { useOverviewExpanded } from './overviewPreference';
import { TrajectoryTimeBreakdown } from './TrajectoryTimeBreakdown';

export function TrajectoryOverviewCard({
  jobs,
  stepCount,
  overview,
}: {
  jobs: AgentJobApi[];
  stepCount: number;
  overview: ComponentProps<typeof ExecutionOverview>;
}) {
  const [expanded, setExpanded] = useOverviewExpanded();
  // The heading button of whichever of the two is shown.
  const headingRef = useRef<HTMLButtonElement | null>(null);
  const toggled = useRef(false);
  const toggle = (next: boolean): void => {
    toggled.current = true;
    setExpanded(next);
  };

  // The strip and the card each have their own heading button, so the one the
  // reader pressed is gone once it has worked: focus goes to the other.
  useEffect(() => {
    if (!toggled.current) return;
    toggled.current = false;
    headingRef.current?.focus();
  }, [expanded]);

  return (
    <div>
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
    <div className="flex max-h-40 flex-col overflow-hidden rounded-xl border border-gray-200 bg-white shadow-[0_1px_2px_rgba(17,24,39,0.025)] dark:border-white/10 dark:bg-gray-900">
      <div className="flex items-center justify-between shrink-0 gap-3 border-b border-gray-100 pl-1.5 pr-3 dark:border-white/5">
        <h2>
          <button
            ref={headingRef}
            type="button"
            aria-expanded={true}
            aria-controls={bodyId}
            onClick={onFold}
            title={t('trajectory.overviewFold')}
            className="flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[12px] font-medium text-gray-700 transition-colors hover:bg-gray-50 hover:text-gray-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus dark:text-gray-200 dark:hover:bg-white/5 dark:hover:text-gray-100"
          >
            <OverviewChevron open />
            {t('trajectory.overview')}
          </button>
        </h2>
        <span className="rounded-md bg-gray-50 px-2 py-0.5 text-[12px] tabular-nums text-gray-500 dark:bg-white/5 dark:text-gray-400">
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
