'use client';

// The tool detail's Timing tab: when the call started and finished, how long
// it took, and which records say so. The Summary tab shows the same rows.

import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';

import { DetailRow, DetailRows, recordedAt } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';

/** The sandbox's own measurement of one call, when the attempt recorded it. */
export interface ToolCallTelemetry {
  timingSource: 'exact' | 'message';
  durationMs: number | null;
}

type TimingProps = {
  step: TrajectoryStep;
  telemetry?: ToolCallTelemetry | null;
  /** The attempt's own measurement applies to this step and replaces its records' interval. */
  exactTiming: boolean;
};

/** The call's start, duration, finish and timing source. */
export function ToolTimingRows({ step, telemetry, exactTiming }: TimingProps) {
  const t = useT();
  return (
    <DetailRows>
      <DetailRow
        label={t('stepDetails.started')}
        tone={exactTiming || !step.timing.startedAt ? 'muted' : 'default'}
      >
        {exactTiming ? t('stepDetails.notRecorded') : recordedAt(step.timing.startedAt, t)}
      </DetailRow>
      <DetailRow
        label={t('stepDetails.duration')}
        tone={step.timing.durationMs === null && !exactTiming ? 'muted' : 'default'}
      >
        {exactTiming
          ? formatDuration(telemetry?.durationMs)
          : step.timing.durationMs === null
            ? t('stepDetails.notRecorded')
            : formatDuration(step.timing.durationMs)}
      </DetailRow>
      {!exactTiming && step.timing.finishedAt ? (
        <DetailRow label={t('stepDetails.finished')}>
          {recordedAt(step.timing.finishedAt, t)}
        </DetailRow>
      ) : null}
      <DetailRow
        label={t('stepDetails.timingSource')}
        tone={exactTiming || step.timing.source ? 'default' : 'muted'}
      >
        {t(
          exactTiming
            ? 'stepDetails.hooks'
            : step.timing.source === 'session_timestamps'
              ? 'stepDetails.sessionTimestamps'
              : 'stepDetails.notRecorded',
        )}
      </DetailRow>
    </DetailRows>
  );
}

/** The Timing tab's content, for the panel that holds it. */
export function ToolTimingTab({ step, telemetry, exactTiming }: TimingProps) {
  const t = useT();
  // Only the readings that need a caveat get a sentence. Exact hook timing has
  // no exposed boundaries, and a call whose records disagree claims no
  // measurement at all. An interval bracketed by two stored records is named by
  // the Timing source row, so it is not explained again here.
  const timingNote = exactTiming
    ? t('stepDetails.hookNote')
    : step.ambiguity
      ? t('stepDetails.ambiguousNote')
      : step.timing.source === 'session_timestamps'
        ? null
        : t('stepDetails.noWindowNote');
  return (
    <>
      <ToolTimingRows step={step} telemetry={telemetry} exactTiming={exactTiming} />
      {timingNote ? <p className="text-[12px] text-secondary">{timingNote}</p> : null}
    </>
  );
}
