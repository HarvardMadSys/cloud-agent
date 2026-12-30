'use client';

import { useT } from '@/components/providers';
import { Fact, Facts } from '@/components/ui/Facts';

import { EmptyNote, TextBlock, TruncationNote } from './StepDetailParts';
import { stripAnsi } from './ansi';
import { resultEmptyText } from './toolStepResult';
import type { TrajectoryStep } from './trajectorySteps';

/** The call's result, its output so far, or why there is none. */
export function ResultState({ step }: { step: TrajectoryStep }) {
  const t = useT();
  if (step.result) {
    return (
      <TextBlock
        text={stripAnsi(resultEmptyText(step, t))}
        what={t('stepDetails.result')}
        height="sm"
      />
    );
  }
  if (step.outputPreview) {
    return (
      <>
        <p className="text-[12px] text-secondary">{t('stepDetails.partialOutput')}</p>
        <TextBlock
          text={stripAnsi(step.outputPreview)}
          what={t('stepDetails.outputSoFar')}
          height="sm"
        />
      </>
    );
  }
  if (step.status === 'waiting') {
    return <EmptyNote>{t('stepDetails.waitingResult')}</EmptyNote>;
  }
  return <EmptyNote>{t('stepDetails.noResult')}</EmptyNote>;
}

export function ToolResultTab({ step }: { step: TrajectoryStep }) {
  const t = useT();
  return step.result ? (
    <>
      <TruncationNote cut={step.spans[0].facts.output_truncated} />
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
    </>
  ) : (
    <>
      <ResultState step={step} />
      {step.status === 'not_recorded' ? (
        <EmptyNote>{t('stepDetails.attemptEnded')}</EmptyNote>
      ) : null}
    </>
  );
}
