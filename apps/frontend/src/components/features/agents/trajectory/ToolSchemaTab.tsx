'use client';

// The tool detail's Schema tab: the tool's name, and that its schema was not
// recorded.

import { useT } from '@/components/providers';

import { DetailRow, DetailRows, EmptyNote } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';
import { stepLabel } from './trajectoryStepText';

/** The Schema tab's content, for the panel that holds it. */
export function ToolSchemaTab({ step }: { step: TrajectoryStep }) {
  const t = useT();
  return (
    <>
      <DetailRows>
        <DetailRow label={t('stepDetails.tool')}>
          <span className="font-mono">{step.toolName ?? stepLabel(t, step)}</span>
        </DetailRow>
      </DetailRows>
      <EmptyNote>{t('stepDetails.noSchema')}</EmptyNote>
      <p className="text-[12px] text-muted">{t('stepDetails.schemaNote')}</p>
    </>
  );
}
