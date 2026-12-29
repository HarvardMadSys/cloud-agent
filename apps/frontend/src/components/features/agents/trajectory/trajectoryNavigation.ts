// Finding and moving between steps: the filters above the list, the step the keyboard moves to
// next, and the address of a step in the page's fragment. An address is built from the step's key,
// since display numbers move when history backfills.

import type { Translator } from '@/lib/i18n/translate';
import { spanIdOf } from '../adapt/turnRows';
import type { TrajectoryLane, TrajectoryStep } from './trajectorySteps';

/** What a filter chip keeps: failed steps, or the steps of one of the overview's lanes. */
export type StepFilter = 'errors' | TrajectoryLane;

/** The chips, in the overview's lane order after Errors. */
export const STEP_FILTERS: readonly StepFilter[] = ['errors', 'input', 'model', 'tools', 'other'];

/**
 * Errors go by the status the records prove, so a run's outcome that names recovered errors is not
 * one of them.
 */
export function matchesFilter(step: TrajectoryStep, filter: StepFilter): boolean {
  if (filter === 'errors') return step.status === 'failed';
  return step.lane === filter;
}

export function filterName(t: Translator, filter: StepFilter): string {
  return t(filter === 'errors' ? 'trajectory.filter.errors' : `trajectory.lane.${filter}`);
}

export function applyStepFilter(
  steps: TrajectoryStep[],
  filter: StepFilter | null,
): TrajectoryStep[] {
  return filter === null ? steps : steps.filter((step) => matchesFilter(step, filter));
}

/**
 * The rows the list draws for the `matches` among `steps`: each match with the step before and
 * after it. `context` holds the keys of the steps that are there only for a match beside them.
 */
export function withContext(
  steps: TrajectoryStep[],
  matches: TrajectoryStep[],
): { shown: TrajectoryStep[]; context: ReadonlySet<string> } {
  if (matches.length === steps.length) return { shown: steps, context: new Set() };
  const kept = new Set(matches.map((step) => step.key));
  const isKept = (index: number) =>
    index >= 0 && index < steps.length && kept.has(steps[index].key);
  const shown = steps.filter((_, at) => isKept(at) || isKept(at - 1) || isKept(at + 1));
  const context = new Set(shown.filter((step) => !kept.has(step.key)).map((step) => step.key));
  return { shown, context };
}

export function filterCounts(steps: TrajectoryStep[]): Record<StepFilter, number> {
  const counts: Record<StepFilter, number> = { errors: 0, input: 0, model: 0, tools: 0, other: 0 };
  for (const step of steps) {
    for (const filter of STEP_FILTERS) if (matchesFilter(step, filter)) counts[filter] += 1;
  }
  return counts;
}

/** The step a span has of its own, or else the one that holds it. */
export function stepOfSpan(steps: TrajectoryStep[], spanId: string): TrajectoryStep | undefined {
  const holds = ({ attemptId, spans }: TrajectoryStep) =>
    spans.some(({ no }) => spanIdOf({ attempt_id: attemptId }, no) === spanId);
  return steps.find(({ key }) => key === spanId) ?? steps.find(holds);
}

/** What the list says when it shows no step. */
export function emptyListNote(
  t: Translator,
  { total, subagentFilter, query }: { total: number; subagentFilter: string; query: string },
): string {
  if (total === 0) return t(subagentFilter ? 'trajectory.noSubagentSteps' : 'trajectory.noSteps');
  return query.trim() === '' ? t('trajectory.noFilterMatch') : t('trajectory.noMatch', { query });
}

/**
 * The listed step after (`1`) or before (`-1`) the selected one. A selection the filter hides
 * moves to the nearest listed step past it; without a selection, the first or last listed step.
 */
export function adjacentStep(
  all: TrajectoryStep[],
  listed: TrajectoryStep[],
  selectedKey: string | null,
  direction: 1 | -1,
): TrajectoryStep | undefined {
  const at = listed.findIndex((step) => step.key === selectedKey);
  if (at >= 0) return listed[at + direction];
  const shown = new Set(listed.map((step) => step.key));
  const from = all.findIndex((step) => step.key === selectedKey);
  if (from < 0) return direction === 1 ? listed[0] : listed.at(-1);
  for (let index = from + direction; index >= 0 && index < all.length; index += direction) {
    if (shown.has(all[index].key)) return all[index];
  }
  return undefined;
}

/**
 * Among every step, so a step the filter hides still has a place to move on from: -1 without one.
 */
function selectedIndex(all: TrajectoryStep[], selectedKey: string | null): number {
  return selectedKey === null ? -1 : all.findIndex((step) => step.key === selectedKey);
}

/** The next listed failed step after the selection, wrapping past the end. */
export function nextError(
  all: TrajectoryStep[],
  listed: TrajectoryStep[],
  selectedKey: string | null,
): TrajectoryStep | undefined {
  const from = selectedIndex(all, selectedKey);
  const place = new Map(all.map((step, index) => [step.key, index]));
  const after = (step: TrajectoryStep) => (place.get(step.key) ?? -1) > from;
  const ordered = [...listed.filter(after), ...listed.filter((step) => !after(step))];
  return ordered.find((step) => step.status === 'failed');
}

/**
 * The first listed step of the run after (`1`) or before (`-1`) the selected step's run. Without a
 * selection, the first run or the last.
 */
export function adjacentRun(
  all: TrajectoryStep[],
  listed: TrajectoryStep[],
  selectedKey: string | null,
  direction: 1 | -1,
): TrajectoryStep | undefined {
  const firsts = listed.filter(
    (step, index) => index === 0 || listed[index - 1].turnNo !== step.turnNo,
  );
  const from = selectedIndex(all, selectedKey);
  if (from < 0) return direction === 1 ? firsts[0] : firsts.at(-1);
  const { turnNo } = all[from];
  const place = new Map(all.map((step, index) => [step.key, index]));
  const others = firsts.filter((step) => step.turnNo !== turnNo);
  return direction === 1
    ? others.find((step) => (place.get(step.key) ?? -1) > from)
    : others.findLast((step) => (place.get(step.key) ?? -1) < from);
}

/**
 * A step's key without its turn's job id, which the run number in the address already names:
 * `tool:<job>:1:toolu_x` reads `tool:1:toolu_x`.
 */
function localId({ key, jobId }: Pick<TrajectoryStep, 'key' | 'jobId'>): string {
  const at = jobId ? key.indexOf(`:${jobId}`) : -1;
  const end = at + jobId.length + 1;
  if (at < 0 || (end < key.length && key[end] !== ':')) return key;
  return key.slice(0, at) + key.slice(end);
}

/** The fragment that names a step: `run-2/step-tool:1:toolu_x`, without the `#`. */
export function stepAnchor(step: Pick<TrajectoryStep, 'key' | 'jobId' | 'turnNo'>): string {
  return `run-${step.turnNo}/step-${encodeURIComponent(localId(step)).replace(/%3A/gi, ':')}`;
}

const ANCHOR = /^#?run-(\d+)\/step-(.+)$/;

export function isStepAnchor(hash: string): boolean {
  return ANCHOR.test(hash);
}

export function stepFromAnchor(steps: TrajectoryStep[], hash: string): TrajectoryStep | undefined {
  const match = ANCHOR.exec(hash);
  if (!match) return undefined;
  let id: string;
  try {
    id = decodeURIComponent(match[2]);
  } catch {
    return undefined;
  }
  const turnNo = Number(match[1]);
  return steps.find((step) => step.turnNo === turnNo && localId(step) === id);
}

export function stepLink(step: Pick<TrajectoryStep, 'key' | 'jobId' | 'turnNo'>): string {
  const { origin, pathname, search } = window.location;
  return `${origin}${pathname}${search}#${stepAnchor(step)}`;
}

/** What the step is made of, one JSON object per line. A turn's prompt is its text. */
export function stepCopyText(step: TrajectoryStep): string {
  if (step.spans.length === 0) return step.inputText ?? step.detail;
  return step.spans.map((span) => JSON.stringify(span)).join('\n');
}
