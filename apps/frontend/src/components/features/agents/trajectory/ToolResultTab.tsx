'use client';

// The tool detail's Result tab: what the call returned and its exit code, or
// what the records say when no result was stored.

import { useT } from '@/components/providers';

import { DetailRow, DetailRows, EmptyNote, TextBlock, TruncationNote } from './StepDetailParts';
import { resultEmptyText, stripAnsi } from './toolStepResult';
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
          <p className="text-[12px] text-muted">{t('stepDetails.ansiStripped')}</p>
        ) : null}
      </>
    );
  }
  if (step.outputPreview) {
    return (
      <>
        <p className="text-[12px] text-gray-500 dark:text-gray-400">
          {t('stepDetails.partialOutput')}
        </p>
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

/** The Result tab's content, for the panel that holds it. */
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
        <DetailRows>
          <DetailRow
            label={t('stepDetails.exitCode')}
            tone={step.result.exitCode === 0 ? 'default' : 'error'}
          >
            {step.result.exitCode}
          </DetailRow>
        </DetailRows>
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
        <p className="text-[12px] text-muted">
          {t(step.status === 'waiting' ? 'stepDetails.attemptRunning' : 'stepDetails.attemptEnded')}
        </p>
      ) : null}
    </>
  );
}
