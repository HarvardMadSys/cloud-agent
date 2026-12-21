'use client';

// The tool detail: what one call actually asked for and what came back.
//
// Payload and Result are read from the stored events, never from the row
// preview. A field that was not recorded says so; a field that was recorded as
// false or 0 is shown as false or 0.

import { useMemo } from 'react';

import { TabPanel } from './StepDetailParts';
import type { TrajectoryStep } from './trajectorySteps';
import { ToolPayloadTab } from './ToolPayloadTab';
import { ToolResultTab } from './ToolResultTab';
import { ToolSchemaTab } from './ToolSchemaTab';
import { ToolSummaryTab } from './ToolSummaryTab';
import { ToolTimingTab, type ToolCallTelemetry } from './ToolTimingTab';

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
  // A step whose records disagree names no single call, so the attempt's own
  // measurement cannot be attributed to it either. Reading it anyway is what
  // put the first duplicate's duration back under a status the projection had
  // already declined to claim.
  const exactTiming =
    !step.ambiguity && telemetry?.timingSource === 'exact' && telemetry.durationMs !== null;

  // The panel stays here for every tab, so a tab switch keeps the same panel
  // element and its scroll position.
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

  if (tab === 'schema') {
    return (
      <TabPanel idPrefix={idPrefix} tab="schema">
        <ToolSchemaTab step={step} />
      </TabPanel>
    );
  }

  if (tab === 'timing') {
    return (
      <TabPanel idPrefix={idPrefix} tab="timing">
        <ToolTimingTab step={step} telemetry={telemetry} exactTiming={exactTiming} />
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
