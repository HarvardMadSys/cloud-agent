// The words a step is shown and searched by, in the reader's language. The projection names every
// step in English and adds the name's key; a name the records carry has no key and reads as
// recorded.

import { translate, type Translator } from '@/lib/i18n/translate';

import { toolCallRowText } from '../conversation/toolCallReading';
import { withoutCodeMarks } from './inlineCode';
import { outcomeDetail } from './runOutcome';
import { setupDetail, setupWords } from './sandboxSetup';
import { taskStepText } from './taskStepText';
import { stepReading } from './toolStepReading';
import type { StepKind, TrajectoryStep } from './trajectorySteps';

/** A name the projection gives a step, rather than one its records carry. */
export type StepLabel =
  | 'user'
  | 'steer'
  | 'assistant'
  | 'thinking'
  | 'subagent'
  | 'emptyAssistant'
  | 'toolResult'
  | 'runtimeRecords'
  | 'shell'
  | 'unnamedTool'
  | 'runCompleted'
  | 'runFailed'
  | 'runStopped'
  | 'runCancelled'
  | 'toolErrors'
  | 'sandboxSetup'
  | 'agentReady'
  | 'agentFinished'
  | 'toolErrorsObserved';

/** The English comes from the dictionary that translates it, so the two cannot drift apart. */
export function stepName(name: StepLabel): { label: string; labelKey: StepLabel } {
  return { label: translate('en', `trajectory.label.${name}`), labelKey: name };
}

export function stepLabel(t: Translator, step: { label: string; labelKey?: StepLabel }): string {
  return step.labelKey === undefined ? step.label : t(`trajectory.label.${step.labelKey}`);
}

/**
 * A step's line in the reader's language: only a run outcome's count and a setup's progress are
 * the projection's own words.
 */
export function stepDetail(t: Translator, step: TrajectoryStep): string {
  if (step.setup) return setupDetail(t, step.setup);
  return step.runOutcome ? outcomeDetail(t, step.runOutcome) : step.detail;
}

/** A message is prose; a call's arguments and a platform record are data, shown as recorded. */
export function isProse(step: TrajectoryStep): boolean {
  return step.kind === 'user' || step.kind === 'assistant';
}

export function stepKind(t: Translator, kind: StepKind): string {
  return t(`trajectory.kind.${kind}`);
}

/** The steps the trajectory numbers and counts: every step but the runtime's own records. */
export function executionSteps(steps: TrajectoryStep[]): TrajectoryStep[] {
  return steps.filter((step) => !step.diagnostic);
}

/** The rows of the step list: the steps, and the platform's records listed without a number. */
export function listedSteps(steps: TrajectoryStep[]): TrajectoryStep[] {
  return steps.filter((step) => !step.diagnostic || step.listed);
}

/**
 * A step's name and kind match in the language they are shown in, so no match looks unexplained.
 */
export function filterSteps(
  steps: TrajectoryStep[],
  query: string,
  t: Translator,
): TrajectoryStep[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return steps;
  return steps.filter((step) => stepSearchText(step, t).includes(needle));
}

export function stepSearchText(step: TrajectoryStep, t: Translator): string {
  // A call the row reads, such as `$ command`, is found by what its row shows.
  const reading = stepReading(step);
  const task = reading ? null : taskStepText(t, step);
  const detail = isProse(step) ? withoutCodeMarks(stepDetail(t, step)) : stepDetail(t, step);
  const shown = reading
    ? toolCallRowText(t, reading)
    : step.setup
      ? setupWords(t, step.setup)
      : withoutCodeMarks(task ?? '');
  return `${stepLabel(t, step)} ${detail} ${shown} ${stepKind(t, step.kind)} ${step.result?.text ?? step.outputPreview ?? ''}`.toLowerCase();
}
