// The words a step is shown and searched by, in the reader's language.
//
// `trajectorySteps.ts` stays free of React and of the reader's language: it
// names every step in English. A name it gives a step itself also carries the
// name's key, and the views say that key in the reader's language. A name the
// records carry (a tool's own name, an event type, a protocol method, a
// lifecycle phase) has no key and reads as recorded in every language.

import { translate, type Translator } from '@/lib/i18n/translate';

import { toolCallRowText } from '../conversation/toolCallReading';
import { outcomeDetail } from './runOutcome';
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
  | 'toolErrors';

/**
 * A step's fields for a name the projection gives it. The English comes from
 * the dictionary that translates it, so the two cannot drift apart.
 */
export function stepName(name: StepLabel): { label: string; labelKey: StepLabel } {
  return { label: translate('en', `trajectory.label.${name}`), labelKey: name };
}

/** A step's name in the reader's language; a name the records carry stays as recorded. */
export function stepLabel(t: Translator, step: { label: string; labelKey?: StepLabel }): string {
  return step.labelKey === undefined ? step.label : t(`trajectory.label.${step.labelKey}`);
}

/**
 * A step's line in the reader's language. The count beside a run's outcome is
 * the projection's own words; any other line reads as recorded.
 */
export function stepDetail(t: Translator, step: TrajectoryStep): string {
  return step.runOutcome ? outcomeDetail(t, step.runOutcome) : step.detail;
}

/** The kind of a step, in the reader's language. */
export function stepKind(t: Translator, kind: StepKind): string {
  return t(`trajectory.kind.${kind}`);
}

/**
 * The steps the trajectory lists and counts: every step but the runtime's
 * diagnostic records, which stay in Run details. Chat's totals under the
 * composer count the same steps, so the two always say the same number.
 */
export function executionSteps(steps: TrajectoryStep[]): TrajectoryStep[] {
  return steps.filter((step) => !step.diagnostic);
}

/**
 * Filter steps by a free-text query.
 *
 * Matching the visible label and preview keeps the filter honest: a step the
 * query cannot be seen to match reads as a broken search. So a step's name and
 * kind match in the language they are shown in, and the English a reader of
 * another language never sees matches nothing.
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
  const shown = reading ? toolCallRowText(t, reading) : (taskStepText(t, step) ?? '');
  return `${stepLabel(t, step)} ${stepDetail(t, step)} ${shown} ${stepKind(t, step.kind)} ${step.result?.text ?? step.outputPreview ?? ''}`.toLowerCase();
}
