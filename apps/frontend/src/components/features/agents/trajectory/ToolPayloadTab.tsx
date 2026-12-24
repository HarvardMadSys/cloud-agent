'use client';

// The tool detail's Payload tab: the arguments the call recorded.

import { useT } from '@/components/providers';

import { EmptyNote, TruncationNote, ValueBlock } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';

/** The Payload tab's content, for the panel that holds it. */
export function ToolPayloadTab({ step }: { step: TrajectoryStep }) {
  const t = useT();
  const callEvent = step.sourceEvents[0];
  return (
    <>
      {step.payloadValue !== undefined ? (
        <ValueBlock value={step.payloadValue} what={t('stepDetails.arguments')} />
      ) : (
        <EmptyNote>{t('stepDetails.noPayload')}</EmptyNote>
      )}
      {step.truncated && callEvent ? <TruncationNote payload={callEvent.payload ?? {}} /> : null}
    </>
  );
}
