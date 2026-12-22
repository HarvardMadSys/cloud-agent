'use client';

// What the host measured of one turn: each attempt's CPU, memory and network, its calls and the
// programs they ran. The turn's tokens are in Usage, and one call's own timing is in its step.

import { useMemo } from 'react';

import { useT } from '@/components/providers';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';

import { toAttemptTelemetry } from '../adapt/resources';
import { displayEvents } from '../adapt/transcriptFold';
import { resourceStats, RunFigures, usageFigures } from '../conversation/FooterFigures';
import {
  AttemptMeasurements,
  coveredPercent,
  partialCoverage,
} from '../measurements/AttemptMeasurements';
import { toolTimings } from '../measurements/toolTimings';
import { useAttemptTelemetry } from '../measurements/useAttemptTelemetry';
import { DetailSection, EmptyNote } from './StepDetailParts';

const NO_EVENTS: AgentThreadEventApi[] = [];

function AttemptFigures({
  jobId,
  job,
  state,
  attemptId,
  events,
}: {
  jobId: string;
  job?: AgentJobApi | null;
  state?: string;
  attemptId: number;
  events: AgentThreadEventApi[];
}) {
  const t = useT();
  const { data, failed, loading, retry } = useAttemptTelemetry(jobId, attemptId, state);
  const timings = useMemo(
    () => toolTimings(displayEvents(events, job ?? undefined)),
    [events, job],
  );
  if (loading) {
    return (
      <p role="status" className="text-[12px] text-secondary">
        {t('turnFooter.loadingAttempt')}
      </p>
    );
  }
  const { durationMs, resources } = data ? toAttemptTelemetry(data) : {};
  const stats = resources ? resourceStats(resources, t) : [];
  return (
    <div className="space-y-2">
      {failed ? (
        <RetryNotice
          message={t('turnFooter.attemptUnavailable')}
          onRetry={retry}
          className="text-[12px]"
        />
      ) : stats.length > 0 ? (
        <p>
          <RunFigures figures={usageFigures(stats, t)} />
        </p>
      ) : (
        <EmptyNote>{t('runDetails.notMeasured')}</EmptyNote>
      )}
      {partialCoverage(resources, stats.length) ? (
        <p role="note" className="text-[12px] text-amber-700 dark:text-amber-400">
          {t('turnFooter.partialDetail', { percent: coveredPercent(resources) })}
        </p>
      ) : null}
      {timings.length === 0 && !resources?.toolCalls.length ? (
        <EmptyNote>{t('runDetails.noToolCalls')}</EmptyNote>
      ) : null}
      <AttemptMeasurements timings={timings} durationMs={durationMs} resources={resources} />
    </div>
  );
}

export function RunMeasurementsTab({
  turnNo,
  jobId,
  job,
  state,
  attempts,
  attemptNumbers,
}: {
  turnNo: number;
  jobId: string;
  /** The turn's row, when the page has it. */
  job?: AgentJobApi | null;
  /** The turn's state: the figures are read again when it changes. */
  state?: string;
  /** The turn's events by attempt id. */
  attempts: Array<[number, AgentThreadEventApi[]]>;
  /** Each attempt's number within the turn, by its id, where the page knows it. */
  attemptNumbers: Map<number, number>;
}) {
  const t = useT();
  const events = new Map(attempts);
  // An attempt that stored no event can still have been measured.
  const ids = [...new Set([...attemptNumbers.keys(), ...events.keys()])].sort((a, b) => a - b);
  return (
    <>
      <h4 className="text-[12px] font-medium text-secondary">
        {t('runDetails.measurementsTitle', { number: turnNo })}
      </h4>
      {ids.length === 0 ? <EmptyNote>{t('runDetails.noAttempts')}</EmptyNote> : null}
      {ids.map((id) => {
        const attempt = attemptNumbers.get(id);
        const figures = (
          <AttemptFigures
            key={id}
            attemptId={id}
            events={events.get(id) ?? NO_EVENTS}
            {...{ jobId, job, state }}
          />
        );
        if (ids.length === 1) return figures;
        return (
          <DetailSection
            key={id}
            title={
              attempt === undefined
                ? `${t('stepDetails.attemptId')} ${id}`
                : t('turnNavigation.attempt', { attempt })
            }
          >
            {figures}
          </DetailSection>
        );
      })}
    </>
  );
}
