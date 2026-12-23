import type { TranslationKey } from '@/lib/i18n/translate';
import type { TrajectoryStep } from './trajectorySteps';

export type AssistantTab = 'summary' | 'preview' | 'raw';

type Tab<T> = { key: T; label: TranslationKey };

const ASSISTANT_TABS: Array<Tab<AssistantTab>> = [
  { key: 'summary', label: 'stepDetails.tab.summary' },
  { key: 'preview', label: 'stepDetails.preview' },
  { key: 'raw', label: 'stepDetails.tab.raw' },
];

export type ToolTab = 'summary' | 'payload' | 'result' | 'timing';

const TOOL_TABS: Array<Tab<ToolTab>> = [
  { key: 'summary', label: 'stepDetails.tab.summary' },
  { key: 'payload', label: 'stepDetails.payload' },
  { key: 'result', label: 'stepDetails.result' },
  { key: 'timing', label: 'stepDetails.timing' },
];

export type HarnessTab = 'systemPrompt' | 'tools';

const HARNESS_TABS: Array<Tab<HarnessTab>> = [
  { key: 'systemPrompt', label: 'stepDetails.tab.systemPrompt' },
  { key: 'tools', label: 'stepDetails.tab.tools' },
];

export type RunTab = 'overview' | 'usage' | 'measurements' | 'raw';

export const RUN_TABS: Array<Tab<RunTab>> = [
  { key: 'overview', label: 'stepDetails.tab.overview' },
  { key: 'usage', label: 'stepDetails.tab.usage' },
  { key: 'measurements', label: 'stepDetails.tab.measurements' },
  { key: 'raw', label: 'stepDetails.tab.raw' },
];

export type EventTab = 'summary' | 'raw';
export type StepTab = AssistantTab | ToolTab | EventTab | HarnessTab;

export type InspectorSelection =
  | { kind: 'step'; stepKey: string; tab: StepTab }
  /**
   * `turnNo` comes from whatever opened the panel, since the conversation's rows may not have been
   * read yet.
   */
  | { kind: 'run'; jobId: string; turnNo: number; tab: RunTab };

const EVENT_TABS: Array<Tab<EventTab>> = [
  { key: 'summary', label: 'stepDetails.tab.summary' },
  { key: 'raw', label: 'stepDetails.tab.raw' },
];

/** A step takes a tab only when it holds something to put in it. */
export function tabsForStep(step: TrajectoryStep): Array<Tab<StepTab>> {
  if (step.kind === 'assistant') return ASSISTANT_TABS;
  if (step.kind === 'tool') return TOOL_TABS;
  return step.harness ? HARNESS_TABS : EVENT_TABS;
}

/** The tab if the newly selected step has it, else the step's own first tab. */
export function normalizeStepTab(step: TrajectoryStep, tab: StepTab): StepTab {
  const tabs = tabsForStep(step);
  return tabs.some((item) => item.key === tab) ? tab : tabs[0].key;
}
