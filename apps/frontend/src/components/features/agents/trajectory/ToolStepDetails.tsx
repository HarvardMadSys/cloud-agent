'use client';

// What one call actually asked for and what came back, never read from the row's preview.

import { TabPanel } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';
import { ToolPayloadTab } from './ToolPayloadTab';
import { ToolResultTab } from './ToolResultTab';
import { ToolSummaryTab } from './ToolSummaryTab';
import { ToolTimingRows } from './ToolTimingTab';

import type { ToolTab } from './trajectoryInspectorTabs';

export function ToolStepDetails({
  step,
  tab,
  parent,
  delegatedSteps = [],
  onSelectStep,
  onSelectTab,
}: {
  step: TrajectoryStep;
  tab: ToolTab;
  parent?: TrajectoryStep;
  delegatedSteps?: TrajectoryStep[];
  onSelectStep?: (key: string) => void;
  onSelectTab: (tab: ToolTab) => void;
}) {
  const idPrefix = `step-${step.key}`;

  if (tab === 'payload') {
    return (
      <TabPanel idPrefix={idPrefix} tab="payload">
        <ToolPayloadTab step={step} />
      </TabPanel>
    );
  }

  if (tab === 'result') {
    return (
      <TabPanel idPrefix={idPrefix} tab="result">
        <ToolResultTab step={step} />
      </TabPanel>
    );
  }

  if (tab === 'timing') {
    return (
      <TabPanel idPrefix={idPrefix} tab="timing">
        <ToolTimingRows step={step} />
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <ToolSummaryTab
        step={step}
        parent={parent}
        delegatedSteps={delegatedSteps}
        onSelectStep={onSelectStep}
        onSelectTab={onSelectTab}
      />
    </TabPanel>
  );
}
