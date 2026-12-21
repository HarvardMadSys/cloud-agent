'use client';

// The execution overview folded to one line: its marks drawn small, and the
// numbers its card shows. A click anywhere on the picture, or on the heading's
// button, opens the full card.

import type { Ref } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import type { TrajectoryLane } from './trajectory';
import type { TimelineModel } from './trajectoryTimeline';
import { useTimeBreakdown } from './useTimeBreakdown';

/** The lane colours of the overview, for the strip's small marks. */
const LANE_TONE: Record<TrajectoryLane, string> = {
  input: 'bg-sky-400',
  model: 'bg-violet-400',
  tools: 'bg-amber-400',
  other: 'bg-gray-300 dark:bg-gray-600',
};
const LANE_ORDER: TrajectoryLane[] = ['input', 'model', 'tools', 'other'];

/** The swatch beside a time breakdown number: the lane its time is spent on. */
export const TIME_SWATCH = { tools: LANE_TONE.tools, other: LANE_TONE.model } as const;

/** Marks a number that is still counting up. */
export function LiveDot() {
  return (
    <span
      aria-hidden="true"
      data-live-dot="true"
      className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-emerald-500 motion-reduce:animate-none"
    />
  );
}

/** The chevron of the overview's heading button: right when folded, down when open. */
export function OverviewChevron({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`h-3 w-3 shrink-0 text-muted transition-transform motion-reduce:transition-none ${open ? 'rotate-90' : ''}`}
    >
      <path d="M6 3.5 10.5 8 6 12.5" />
    </svg>
  );
}

/** The overview's marks at strip size: one thin row per lane, nothing to select. */
function MiniTimeline({ model, onOpen }: { model: TimelineModel; onOpen: () => void }) {
  const lanes = LANE_ORDER.filter((lane) => model.spans.some((span) => span.lane === lane));
  const fullSpan = Math.max(Number.EPSILON, model.end - model.start);
  return (
    <div
      aria-hidden="true"
      data-overview-mini="true"
      onClick={onOpen}
      className="relative h-4 min-w-0 flex-1 cursor-pointer overflow-hidden"
    >
      {lanes.map((lane, row) => (
        <div
          key={lane}
          className="absolute inset-x-0 h-[3px] rounded-full bg-gray-100 dark:bg-white/[0.06]"
          style={{ top: row * 4 + (16 - lanes.length * 4 + 1) / 2 }}
        >
          {model.spans
            .filter((span) => span.lane === lane)
            .map((span) => (
              <span
                key={span.key}
                className={`absolute inset-y-0 min-w-[2px] rounded-full ${span.isError ? 'bg-rose-400' : LANE_TONE[lane]}`}
                style={{
                  left: `${((span.start - model.start) / fullSpan) * 100}%`,
                  width: `${((span.end - span.start) / fullSpan) * 100}%`,
                }}
              />
            ))}
        </div>
      ))}
    </div>
  );
}

/** A number of the strip, named for screen readers and in a tooltip with what it counts. */
function StripNumber({
  label,
  value,
  tip,
  swatch,
  live = false,
  detail = false,
}: {
  label: string;
  value: string;
  /** What the number counts: the card's hover text for it (`metrics.ts`). */
  tip: string;
  swatch?: string;
  live?: boolean;
  /** Left out when the strip is too narrow for every number. */
  detail?: boolean;
}) {
  return (
    <div
      title={`${label}: ${value}\n${tip}`}
      className={`flex items-center gap-1.5 ${detail ? 'trajectory-strip-detail' : ''}`}
    >
      <dt className="sr-only">{label}</dt>
      {swatch ? <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${swatch}`} /> : null}
      <dd className="flex items-center gap-1.5 whitespace-nowrap">
        {value}
        {live ? <LiveDot /> : null}
      </dd>
    </div>
  );
}

export function OverviewStrip({
  jobs,
  model,
  stepCount,
  headingRef,
  onOpen,
}: {
  jobs: AgentJobApi[];
  model: TimelineModel;
  stepCount: number;
  /** The heading's button, for the card to move focus to it when it folds. */
  headingRef?: Ref<HTMLButtonElement>;
  onOpen: () => void;
}) {
  const t = useT();
  const { execution, tools, other, live } = useTimeBreakdown(jobs);
  return (
    <div
      data-testid="trajectory-overview-strip"
      className="trajectory-overview-strip flex h-8 items-center gap-3 rounded-xl border border-gray-200 bg-white pl-1.5 pr-3 shadow-[0_1px_2px_rgba(17,24,39,0.025)] dark:border-white/10 dark:bg-gray-900"
    >
      <h2 className="shrink-0">
        <button
          ref={headingRef}
          type="button"
          aria-expanded={false}
          onClick={onOpen}
          title={t('trajectory.overviewOpen')}
          className="flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[12px] font-medium text-gray-700 transition-colors hover:bg-gray-50 hover:text-gray-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gray-700 dark:text-gray-200 dark:hover:bg-white/5 dark:hover:text-gray-100 dark:focus-visible:ring-gray-200"
        >
          <OverviewChevron open={false} />
          <span className="trajectory-strip-title">{t('trajectory.overview')}</span>
        </button>
      </h2>
      <MiniTimeline model={model} onOpen={onOpen} />
      <dl className="flex shrink-0 items-center gap-3 text-[12px] tabular-nums text-gray-600 dark:text-gray-300">
        <StripNumber
          label={t('trajectory.time.execution')}
          value={execution}
          tip={t('metric.recordedExecution')}
          live={live}
        />
        <StripNumber
          label={t('trajectory.time.tools')}
          value={tools}
          tip={t('metric.usingTools')}
          swatch={TIME_SWATCH.tools}
          detail
        />
        <StripNumber
          label={t('trajectory.time.other')}
          value={other}
          tip={t('metric.otherWork')}
          swatch={TIME_SWATCH.other}
          detail
        />
      </dl>
      <span className="shrink-0 whitespace-nowrap text-[12px] tabular-nums text-gray-500 dark:text-gray-400">
        {t(stepCount === 1 ? 'trajectory.steps.one' : 'trajectory.steps.other', {
          count: stepCount,
        })}
      </span>
    </div>
  );
}
