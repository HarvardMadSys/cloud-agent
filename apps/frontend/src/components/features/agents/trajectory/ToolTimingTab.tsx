'use client';

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Fact, Facts } from '@/components/ui/Facts';
import type { TranslationKey } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';

import { recordedAt } from './StepDetailParts';
import type { StepTiming, TrajectoryStep } from './trajectorySteps';

/** What the clock that timed a call is, with a word on one that needs it. */
const SOURCE: Record<
  NonNullable<StepTiming['clock']>,
  { name: TranslationKey; note?: TranslationKey }
> = {
  exact: { name: 'stepDetails.hooks', note: 'stepDetails.hookNote' },
  read: { name: 'stepDetails.sessionTimestamps' },
  stored: { name: 'stepDetails.storedTimes' },
};

const GOES_ON = {
  running: 'stepDetails.backgroundRunning',
  left: 'executions.status.leftRunning',
} as const;

/** A fact's name with an (i) beside it, where there is something to say. */
function Named({ name, note }: { name: TranslationKey; note?: TranslationKey }) {
  const t = useT();
  return note === undefined ? (
    t(name)
  ) : (
    <>
      {t(name)} <About name={t(name)}>{t(note)}</About>
    </>
  );
}

/** The call's start, duration, finish and timing source, and the end of what it left running. */
export function ToolTimingRows({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const { clock, startedAt, finishedAt, durationMs, readMs, background } = step.timing;
  const source = clock === null ? undefined : SOURCE[clock];
  return (
    <Facts look="small">
      <Fact label={t('stepDetails.started')} tone={startedAt ? 'default' : 'muted'}>
        {recordedAt(startedAt, t)}
      </Fact>
      <Fact label={t('stepDetails.duration')} tone={durationMs === null ? 'muted' : 'default'}>
        {formatDuration(durationMs) ?? t('stepDetails.notRecorded')}
      </Fact>
      {readMs === null ? null : (
        <Fact label={<Named name="stepDetails.callToResult" note="stepDetails.callToResultNote" />}>
          {formatDuration(readMs)}
        </Fact>
      )}
      {finishedAt ? (
        <Fact label={t('stepDetails.finished')}>{recordedAt(finishedAt, t)}</Fact>
      ) : null}
      {background && background.status !== 'ended' ? (
        <Fact label={t('stepDetails.background')}>{t(GOES_ON[background.status])}</Fact>
      ) : background ? (
        <Fact
          label={t('stepDetails.backgroundEnded')}
          tone={background.endedAt ? 'default' : 'muted'}
        >
          {[recordedAt(background.endedAt, t), formatDuration(background.durationMs)]
            .filter(Boolean)
            .join(' · ')}
        </Fact>
      ) : null}
      <Fact
        label={<Named name="stepDetails.timingSource" note={source?.note} />}
        tone={source ? 'default' : 'muted'}
      >
        {t(source?.name ?? 'stepDetails.notRecorded')}
      </Fact>
    </Facts>
  );
}
