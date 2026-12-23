'use client';

// The per-turn account: how long it took and what it consumed. A number that was not measured is
// never rendered as one, and timings derived from message arrival are labelled approximate.

import { useMemo, type ReactElement } from 'react';

import { useT } from '@/components/providers';
import {
  AttemptMeasurements,
  coveredPercent,
  hasProcessObservation,
  partialCoverage,
} from '../measurements/AttemptMeasurements';
import { toolTimings } from '../measurements/toolTimings';
import type { AgentJob } from '../types';
import {
  pendingDetails,
  resourceStats,
  RunFigures,
  usageFigures,
  type PendingFigures,
} from './FooterFigures';
import { useFooterControls, type FooterDisclosure } from './useFooterDisclosure';

const BOX =
  'rounded-lg border border-gray-200 dark:border-white/10 bg-gray-50/60 dark:bg-gray-900/60 px-3 py-2';
const HEADER = 'flex flex-wrap items-center gap-x-3 gap-y-1 text-gray-600 dark:text-gray-400';

/**
 * Settled, the line sits above the turn's results. Live, it follows View execution in the turn's
 * action row, so the first call adds no line; what it opens takes the row's next line.
 */
const FRAMES = {
  settled: {
    section: 'mt-3 text-[12px]',
    header: HEADER,
    opened: 'mt-1',
  },
  // In a row whose buttons are padded, so that on a line of its own it starts where they do.
  live: {
    section: 'contents text-[12px]',
    header: `min-h-7 px-1.5 ${HEADER}`,
    opened: 'mx-1.5 min-w-0 basis-full',
  },
};

export type TurnFooterVariant = keyof typeof FRAMES;

export function TurnFooter({
  job,
  attemptNo,
  variant,
  disclosure,
  pending,
  failure,
}: {
  job: AgentJob;
  attemptNo?: number;
  /** `live` while the shown attempt is the one still running. */
  variant: TurnFooterVariant;
  disclosure: FooterDisclosure;
  pending?: PendingFigures;
  /** Stands in the line in place of the figures that could not be read. */
  failure?: ReactElement;
}) {
  const t = useT();
  const frame = FRAMES[variant];
  const selectedTelemetry =
    attemptNo !== undefined && attemptNo > 0
      ? job.attempts.find((attempt) => attempt.no === attemptNo)?.telemetry
      : job;
  // Scoped to the attempt on screen, as the transcript above is.
  const timings = useMemo(() => toolTimings(job.events, attemptNo), [job.events, attemptNo]);
  const resources = selectedTelemetry?.resources;
  const stats = resources ? resourceStats(resources, t) : [];
  const hasDetails = timings.length > 0 || hasProcessObservation(resources);
  const partial = partialCoverage(resources, stats.length);
  const controls = useFooterControls(disclosure, hasDetails, partial);
  const { details: open, partial: showPartialDetails } = controls.opened;

  const figures = usageFigures(stats, t, pending, failure);
  if (partial) {
    figures.push({
      key: 'partial',
      node: (
        <button
          ref={controls.partial}
          type="button"
          onClick={() => controls.toggle('partial')}
          aria-expanded={showPartialDetails}
          className="text-amber-700 dark:text-amber-400 underline-offset-2 hover:underline"
        >
          {t('turnFooter.partial')}
        </button>
      ),
    });
  }
  if (hasDetails) {
    figures.push({
      key: 'details',
      node: (
        <button
          ref={controls.details}
          type="button"
          onClick={() => controls.toggle('details')}
          aria-expanded={open}
          className="text-secondary underline-offset-2 hover:text-foreground hover:underline"
        >
          {open
            ? t('turnFooter.hide')
            : t(timings.length > 0 ? 'turnFooter.measurements' : 'turnFooter.processDetails')}
        </button>
      ),
    });
  } else if (pending?.details) {
    figures.push(pendingDetails(t));
  }
  if (figures.length === 0) return null;

  return (
    <section className={frame.section} {...controls.handlers}>
      <div className={frame.header}>
        <RunFigures figures={figures} />
      </div>
      {partial && showPartialDetails ? (
        <p
          className={`${frame.opened} text-[12px] leading-relaxed text-gray-600 dark:text-gray-400`}
        >
          {t('turnFooter.partialDetail', { percent: coveredPercent(resources) })}
        </p>
      ) : null}
      {open && hasDetails ? (
        <div className={`${frame.opened} ${BOX}`}>
          <AttemptMeasurements
            timings={timings}
            durationMs={selectedTelemetry?.durationMs}
            resources={resources}
          />
        </div>
      ) : null}
    </section>
  );
}
