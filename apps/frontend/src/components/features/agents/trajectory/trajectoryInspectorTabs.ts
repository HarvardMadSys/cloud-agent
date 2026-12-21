import type { TranslationKey } from '@/lib/i18n/translate';
import type { TrajectoryStep } from './trajectorySteps';

export type AssistantTab = 'summary' | 'preview' | 'raw';

/** A tab and the key of its name. */
type Tab<T> = { key: T; label: TranslationKey };

const ASSISTANT_TABS: Array<Tab<AssistantTab>> = [
  { key: 'summary', label: 'stepDetails.tab.summary' },
  { key: 'preview', label: 'stepDetails.preview' },
  { key: 'raw', label: 'stepDetails.tab.raw' },
];

// No Schema tab: no runtime records the definition a model was given with a
// call, so the tab could only ever say that.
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

export type RunTab = 'overview' | 'usage' | 'raw';

export const RUN_TABS: Array<Tab<RunTab>> = [
  { key: 'overview', label: 'stepDetails.tab.overview' },
  { key: 'usage', label: 'stepDetails.tab.usage' },
  { key: 'raw', label: 'stepDetails.tab.raw' },
];

export type EventTab = 'summary' | 'raw';
export type StepTab = AssistantTab | ToolTab | EventTab | HarnessTab;

export type InspectorSelection =
  | { kind: 'step'; stepKey: string; tab: StepTab }
  /** `turnNo` comes from whatever opened the panel, so a turn stays itself
   *  even when the conversation's rows have not been read yet. */
  | { kind: 'run'; jobId: string; turnNo: number; tab: RunTab };

const EVENT_TABS: Array<Tab<EventTab>> = [
  { key: 'summary', label: 'stepDetails.tab.summary' },
  { key: 'raw', label: 'stepDetails.tab.raw' },
];

/**
 * The tabs a step actually has.
 *
 * A step takes a tab only when it holds something to put in it. An event whose
 * runtime reported a harness is that report and nothing else — the two tabs
 * that read it, with no Summary or Raw around them — and an event that
 * reported none keeps Summary and Raw rather than opening views that would
 * have to explain their own emptiness.
 */
export function tabsForStep(step: TrajectoryStep): Array<Tab<StepTab>> {
  if (step.kind === 'assistant') return ASSISTANT_TABS;
  if (step.kind === 'tool') return TOOL_TABS;
  return step.harness ? HARNESS_TABS : EVENT_TABS;
}

/**
 * Whether a tab belongs to the newly selected step, or must fall back.
 *
 * The fallback is the step's own first tab rather than a fixed name: a step
 * whose views do not include Summary must not silently land on one that is not
 * offered, or the strip and the panel would disagree about what is open.
 */
export function normalizeStepTab(step: TrajectoryStep, tab: StepTab): StepTab {
  const tabs = tabsForStep(step);
  return tabs.some((item) => item.key === tab) ? tab : tabs[0].key;
}
