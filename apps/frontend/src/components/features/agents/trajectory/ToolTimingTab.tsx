'use client';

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

/**
 * The interval between the call's stored records, which the step list shows,
 * beside the sandbox's own measurement of the same call.
 */
function CallToResult({ step }: { step: TrajectoryStep }) {
  const t = useT();
  if (step.timing.durationMs === null) return null;
  return (
    <DetailRow label={t('stepDetails.callToResult')} tip={t('stepDetails.callToResultNote')}>
      {formatDuration(step.timing.durationMs)}
    </DetailRow>
  );
}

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
      {exactTiming ? <CallToResult step={step} /> : null}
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

export function ToolTimingTab({ step, telemetry, exactTiming }: TimingProps) {
  const t = useT();
  // Only the readings that need a caveat get a sentence.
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
      {exactTiming && step.timing.durationMs !== null ? (
        <p className="text-[12px] text-secondary">{t('stepDetails.callToResultNote')}</p>
      ) : null}
    </>
  );
}
