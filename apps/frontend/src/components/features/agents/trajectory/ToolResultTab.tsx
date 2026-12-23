'use client';

import { useT } from '@/components/providers';
import { Fact, Facts } from '@/components/ui/Facts';

import { EmptyNote, TextBlock, TruncationNote } from './StepDetailParts';
import { stripAnsi } from './ansi';
import { resultEmptyText } from './toolStepResult';
import type { StoredEvent, TrajectoryStep } from './trajectorySteps';

/** The call's result, its output so far, or why there is none. */
export function ResultState({ step }: { step: TrajectoryStep }) {
  const t = useT();
  if (step.result) {
    const { text, stripped } = stripAnsi(resultEmptyText(step, t));
    return (
      <>
        <TextBlock text={text} what={t('stepDetails.result')} maxHeight="max-h-40" />
        {stripped ? (
          <p className="text-[12px] text-secondary">{t('stepDetails.ansiStripped')}</p>
        ) : null}
      </>
    );
  }
  if (step.outputPreview) {
    return (
      <>
        <p className="text-[12px] text-secondary">{t('stepDetails.partialOutput')}</p>
        <TextBlock
          text={stripAnsi(step.outputPreview).text}
          what={t('stepDetails.outputSoFar')}
          maxHeight="max-h-40"
        />
      </>
    );
  }
  if (step.status === 'waiting') {
    return <EmptyNote>{t('stepDetails.waitingResult')}</EmptyNote>;
  }
  return <EmptyNote>{t('stepDetails.noResult')}</EmptyNote>;
}

export function ToolResultTab({
  step,
  resultEvents,
}: {
  step: TrajectoryStep;
  /** The step's stored `tool_result` events. */
  resultEvents: StoredEvent[];
}) {
  const t = useT();
  return step.result ? (
    <>
      <TruncationNote payload={resultEvents[0]?.payload ?? {}} />
      <ResultState step={step} />
      {step.result.exitCode !== null ? (
        <Facts look="small">
          <Fact
            label={t('stepDetails.exitCode')}
            tone={step.result.exitCode === 0 ? 'default' : 'error'}
          >
            {step.result.exitCode}
          </Fact>
        </Facts>
      ) : null}
      {step.ambiguity === 'duplicate_result' ? (
        <p role="note" className="text-[12px] text-amber-700 dark:text-amber-300">
          {t('stepDetails.duplicateResult')}
        </p>
      ) : null}
    </>
  ) : (
    <>
      <ResultState step={step} />
      {resultEvents.length === 0 ? (
        <p className="text-[12px] text-secondary">
          {t(step.status === 'waiting' ? 'stepDetails.attemptRunning' : 'stepDetails.attemptEnded')}
        </p>
      ) : null}
    </>
  );
}
