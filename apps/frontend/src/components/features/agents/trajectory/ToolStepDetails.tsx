'use client';

// What one call actually asked for and what came back, read from the stored events, never from the
// row preview.

import { useMemo } from 'react';

import { TabPanel } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';
import { ToolPayloadTab } from './ToolPayloadTab';
import { ToolResultTab } from './ToolResultTab';
import { ToolSummaryTab } from './ToolSummaryTab';
import { ToolTimingRows, type ToolCallTelemetry } from './ToolTimingTab';

import type { ToolTab } from './trajectoryInspectorTabs';

export function ToolStepDetails({
  step,
  tab,
  parent,
  delegatedSteps = [],
  telemetry,
  onSelectStep,
  onSelectTab,
}: {
  step: TrajectoryStep;
  tab: ToolTab;
  parent?: TrajectoryStep;
  delegatedSteps?: TrajectoryStep[];
  telemetry?: ToolCallTelemetry | null;
  onSelectStep?: (key: string) => void;
  onSelectTab: (tab: ToolTab) => void;
}) {
  const idPrefix = `step-${step.key}`;
  const resultEvents = useMemo(
    () => step.sourceEvents.filter((event) => event.event_type === 'tool_result'),
    [step.sourceEvents],
  );
  // A step whose records disagree names no single call, so the attempt's own measurement cannot be
  // attributed to it either.
  const exactTiming =
    !step.ambiguity && telemetry?.timingSource === 'exact' && telemetry.durationMs !== null;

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
        <ToolResultTab step={step} resultEvents={resultEvents} />
      </TabPanel>
    );
  }

  if (tab === 'timing') {
    return (
      <TabPanel idPrefix={idPrefix} tab="timing">
        <ToolTimingRows step={step} telemetry={telemetry} exactTiming={exactTiming} />
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="summary">
      <ToolSummaryTab
        step={step}
        parent={parent}
        delegatedSteps={delegatedSteps}
        resultEvents={resultEvents}
        telemetry={telemetry}
        exactTiming={exactTiming}
        onSelectStep={onSelectStep}
        onSelectTab={onSelectTab}
      />
    </TabPanel>
  );
}
