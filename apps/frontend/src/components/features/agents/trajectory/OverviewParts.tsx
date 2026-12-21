'use client';

// The pieces of the execution overview around its marks: the projection
// controls above it, the axis under it with the grid behind the marks, and
// the breaks a compressed time projection leaves where it took idle time out.

import { Fragment } from 'react';

import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { Translator } from '@/lib/i18n/translate';
import type { AxisTick } from './trajectoryAxis';
import type { DomainRange, TimelineMode, TimelineModel } from './trajectoryTimeline';

/** A control above the picture: quiet, small, and secondary to it. */
const CONTROL =
  'flex h-5 min-w-[1.25rem] items-center justify-center rounded-md border border-gray-200 px-1 text-[12px] leading-none text-gray-500 transition-colors hover:border-gray-300 hover:text-gray-900 disabled:cursor-not-allowed disabled:opacity-40 aria-pressed:border-gray-400 aria-pressed:text-gray-900 dark:border-white/10 dark:text-gray-400 dark:hover:border-white/20 dark:hover:text-gray-100 dark:aria-pressed:border-white/30 dark:aria-pressed:text-gray-100';

/** A tick label this close to an edge is aligned to that edge, so it is not cut off. */
const EDGE_LABEL_FRACTION = 0.04;

/** Steps or Time, and in Time whether idle gaps are compressed. */
export function OverviewControls({
  mode,
  onModeChange,
  timed,
  compressed,
  onCompressedChange,
}: {
  mode: TimelineMode;
  onModeChange: (mode: TimelineMode) => void;
  timed: boolean;
  compressed: boolean;
  onCompressedChange: (compressed: boolean) => void;
}) {
  const t = useT();
  return (
    <div className="flex items-center gap-2">
      <div className="flex items-center gap-1" role="group" aria-label={t('trajectory.mode')}>
        <button
          type="button"
          aria-pressed={mode === 'steps'}
          title={t('trajectory.byOrderTitle')}
          onClick={() => onModeChange('steps')}
          className={CONTROL}
        >
          {t('trajectory.byOrder')}
        </button>
        <button
          type="button"
          aria-pressed={mode === 'time'}
          disabled={!timed}
          title={t(timed ? 'trajectory.byTimeTitle' : 'trajectory.noTiming')}
          onClick={() => onModeChange('time')}
          className={CONTROL}
        >
          {t('trajectory.byTime')}
        </button>
      </div>
      {mode === 'time' && timed ? (
        <button
          type="button"
          aria-pressed={compressed}
          title={t('trajectory.compressGapsTitle')}
          onClick={() => onCompressedChange(!compressed)}
          className={CONTROL}
        >
          {t('trajectory.compressGaps')}
        </button>
      ) : null}
    </div>
  );
}

function fractionIn(window: DomainRange, at: number): number {
  return (at - window.start) / Math.max(Number.EPSILON, window.end - window.start);
}

/** Faint lines behind the marks, one per tick. */
export function OverviewGrid({ ticks, window }: { ticks: AxisTick[]; window: DomainRange }) {
  return (
    <>
      {ticks.map((tick) => (
        <span
          key={tick.at}
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 w-px bg-gray-100 dark:bg-white/[0.06]"
          style={{ left: `${fractionIn(window, tick.at) * 100}%` }}
        />
      ))}
    </>
  );
}

/** The tick labels under the track, for the window on screen. */
export function OverviewAxis({ ticks, window }: { ticks: AxisTick[]; window: DomainRange }) {
  return (
    <div
      aria-hidden="true"
      data-timeline-axis="true"
      className="relative h-4 min-w-0 flex-1 overflow-hidden text-[12px] leading-none tabular-nums text-muted"
    >
      {ticks.map((tick) => {
        const fraction = fractionIn(window, tick.at);
        const shift =
          fraction < EDGE_LABEL_FRACTION
            ? '0'
            : fraction > 1 - EDGE_LABEL_FRACTION
              ? '-100%'
              : '-50%';
        return (
          <span
            key={tick.at}
            data-axis-tick={tick.label}
            className="absolute top-0.5 whitespace-nowrap"
            style={{ left: `${fraction * 100}%`, transform: `translateX(${shift})` }}
          >
            {tick.label}
          </span>
        );
      })}
    </div>
  );
}

/** What a break says when the pointer rests on it. */
export function breakTitle(t: Translator, removedMs: number): string {
  return t('trajectory.gapRemoved', { duration: formatDuration(removedMs) ?? '' });
}

/**
 * A break across the lanes wherever a compressed projection took idle time
 * out. Each is two layers. The dashed line is drawn over the marks and lets
 * the pointer through, so a mark that meets the break keeps its hover and its
 * click. The tooltip sits under the marks, where the pointer reaches it
 * wherever no mark is drawn. Render before the marks.
 */
export function BreakMarkers({ model }: { model: TimelineModel }) {
  const t = useT();
  const fullSpan = Math.max(Number.EPSILON, model.end - model.start);
  return (
    <>
      {model.breaks.map((gap) => {
        const left = `${((gap.at - model.start) / fullSpan) * 100}%`;
        return (
          <Fragment key={gap.at}>
            <span
              data-timeline-break={gap.removedMs}
              title={breakTitle(t, gap.removedMs)}
              className="absolute inset-y-0 w-[5px] -translate-x-1/2"
              style={{ left }}
            />
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 z-[5] w-[5px] -translate-x-1/2 border-x border-dashed border-gray-400 bg-white dark:border-gray-500 dark:bg-gray-900"
              style={{ left }}
            />
          </Fragment>
        );
      })}
    </>
  );
}
