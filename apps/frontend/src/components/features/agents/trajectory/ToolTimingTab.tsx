'use client';

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { formatDuration } from '@/lib/metricFormat';
import { Fact, Facts } from '@/components/ui/Facts';

import { recordedAt } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';

/**
 * The interval between the call's stored records, which the step list shows,
 * beside the sandbox's own measurement of the same call.
 */
function CallToResult({ step }: { step: TrajectoryStep }) {
  const t = useT();
  if (step.timing.durationMs === null) return null;
  return (
    <Fact
      label={
        <>
          {t('stepDetails.callToResult')}{' '}
          <About name={t('stepDetails.callToResult')}>{t('stepDetails.callToResultNote')}</About>
        </>
      }
    >
      {formatDuration(step.timing.durationMs)}
    </Fact>
  );
}

/** Where the call's time comes from, with an (i) for the sources that need a word. */
function TimingSource({ step, exactTiming }: { step: TrajectoryStep; exactTiming: boolean }) {
  const t = useT();
  const label = t('stepDetails.timingSource');
  const note = exactTiming
    ? t('stepDetails.hookNote')
    : step.ambiguity
      ? t('stepDetails.ambiguousNote')
      : null;
  return (
    <Fact
      label={
        note ? (
          <>
            {label} <About name={label}>{note}</About>
          </>
        ) : (
          label
        )
      }
      tone={exactTiming || step.timing.source ? 'default' : 'muted'}
    >
      {t(
        exactTiming
          ? 'stepDetails.hooks'
          : step.timing.source === 'session_timestamps'
            ? 'stepDetails.sessionTimestamps'
            : 'stepDetails.notRecorded',
      )}
    </Fact>
  );
}

/** The call's start, duration, finish and timing source. */
export function ToolTimingRows({
  step,
  measuredMs,
}: {
  step: TrajectoryStep;
  /** The sandbox's own measurement of the call, which replaces its records' interval. */
  measuredMs: number | null;
}) {
  const t = useT();
  const exactTiming = measuredMs !== null;
  return (
    <Facts look="small">
      <Fact
        label={t('stepDetails.started')}
        tone={exactTiming || !step.timing.startedAt ? 'muted' : 'default'}
      >
        {exactTiming ? t('stepDetails.notRecorded') : recordedAt(step.timing.startedAt, t)}
      </Fact>
      <Fact
        label={t('stepDetails.duration')}
        tone={step.timing.durationMs === null && !exactTiming ? 'muted' : 'default'}
      >
        {exactTiming
          ? formatDuration(measuredMs)
          : step.timing.durationMs === null
            ? t('stepDetails.notRecorded')
            : formatDuration(step.timing.durationMs)}
      </Fact>
      {exactTiming ? <CallToResult step={step} /> : null}
      {!exactTiming && step.timing.finishedAt ? (
        <Fact label={t('stepDetails.finished')}>{recordedAt(step.timing.finishedAt, t)}</Fact>
      ) : null}
      <TimingSource step={step} exactTiming={exactTiming} />
    </Facts>
  );
}
