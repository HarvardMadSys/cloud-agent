'use client';

// The execution overview folded to one line, which is the run's summary:
// Elapsed first and largest, the step count, its marks drawn small, and the
// button that opens the full card. Elapsed's tooltip names its parts, which
// the card draws. A click anywhere on the picture opens the card too. The line
// has no frame: it is the page's heading for the list under it.

import type { Ref } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobApi } from '@/lib/api/agents';
import type { TrajectoryLane } from './trajectory';
import type { TimelineModel } from './trajectoryTimeline';
import { elapsedNote, useTimeBreakdown } from './useTimeBreakdown';

/**
 * The lanes' tones, for the strip's small marks, the card's and the filter
 * chips': blue for the user, violet for the assistant and amber for tools, the
 * colours the list's rows name their steps in (`ACTOR_INK`). Red is left for a
 * failed step alone.
 */
export const LANE_TONE: Record<TrajectoryLane, string> = {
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
      className="h-1.5 w-1.5 shrink-0 ui-pulse rounded-full bg-emerald-500 motion-reduce:animate-none"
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
      className={`h-3 w-3 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none ${open ? 'rotate-90' : ''}`}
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
  const { execution, tools, other, approximate, leftOut, live } = useTimeBreakdown(jobs);
  const note = elapsedNote(execution, leftOut.execution);
  const partMissing = execution !== '—' && (tools === '—' || other === '—');
  const label = t('trajectory.time.execution');
  return (
    <div
      data-testid="trajectory-overview-strip"
      className="trajectory-overview-strip flex h-8 items-center gap-3 pl-3"
    >
      <dl className="flex shrink-0 items-baseline text-[15px] font-semibold tabular-nums tracking-[-0.01em] text-foreground">
        <div
          title={[
            `${label}: ${execution}`,
            ...(note ? [t(note)] : []),
            t('trajectory.time.split', { tools, other }),
            ...(partMissing ? [t('trajectory.time.unavailable')] : []),
            t('metric.recordedExecution'),
            ...(approximate ? [t('trajectory.time.approximate')] : []),
          ].join('\n')}
          className="flex items-center gap-1.5"
        >
          <dt className="sr-only">{label}</dt>
          <dd className="flex items-center gap-1.5 whitespace-nowrap">
            {execution}
            {live ? <LiveDot /> : null}
          </dd>
        </div>
      </dl>
      <span className="shrink-0 whitespace-nowrap text-[12px] tabular-nums text-muted">
        {t(stepCount === 1 ? 'trajectory.steps.one' : 'trajectory.steps.other', {
          count: stepCount,
        })}
      </span>
      <MiniTimeline model={model} onOpen={onOpen} />
      <h2 className="shrink-0">
        <button
          ref={headingRef}
          type="button"
          aria-expanded={false}
          onClick={onOpen}
          title={t('trajectory.overviewOpen')}
          className="ui-focus-ring flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[12px] text-secondary transition-colors hover:bg-surface-hover hover:text-foreground"
        >
          <span className="trajectory-strip-title">{t('trajectory.overview')}</span>
          <OverviewChevron open={false} />
        </button>
      </h2>
    </div>
  );
}
