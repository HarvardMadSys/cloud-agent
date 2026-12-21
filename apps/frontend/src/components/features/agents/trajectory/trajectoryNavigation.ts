// Finding and moving between steps: the filters above the list, the step the
// keyboard moves to next, and the address of a step in the page's fragment.
//
// Everything here reads a step's recorded status, lane and identity. Display
// numbers move when history backfills, so a step's address is built from its
// key, never from its position or its step number.

import type { Translator } from '@/lib/i18n/translate';
import type { TrajectoryLane } from './trajectory';
import type { TrajectoryStep } from './trajectorySteps';

/**
 * What a filter chip keeps: failed steps, a lane, the reader's own messages,
 * or every other step. Tools, Model, User/Steer and Other split the list
 * between them, so their counts always add up to the step total.
 */
export type StepFilter = 'errors' | 'tools' | 'model' | 'user' | 'other';

export const STEP_FILTERS: readonly StepFilter[] = ['errors', 'tools', 'model', 'user', 'other'];

/** The stored event a steer is recorded as, before or after its row reads as the user's. */
const STEER_EVENT = 'user_message';

/**
 * Whether `step` is one `filter` keeps. Errors go by the status the records
 * prove, so a run's outcome that names recovered errors is not one of them.
 * Tools and Model are the overview's lanes of the same name, so a chip and its
 * lane count the same steps.
 */
export function matchesFilter(step: TrajectoryStep, filter: StepFilter): boolean {
  if (filter === 'errors') return step.status === 'failed';
  if (filter === 'tools') return step.lane === 'tools';
  if (filter === 'model') return step.lane === 'model';
  if (filter === 'user') return isUserStep(step);
  return step.lane !== 'tools' && step.lane !== 'model' && !isUserStep(step);
}

function isUserStep(step: TrajectoryStep): boolean {
  return (
    step.actor === 'user' || step.sourceEvents.some((event) => event.event_type === STEER_EVENT)
  );
}

export function applyStepFilter(
  steps: TrajectoryStep[],
  filter: StepFilter | null,
): TrajectoryStep[] {
  return filter === null ? steps : steps.filter((step) => matchesFilter(step, filter));
}

export function filterCounts(steps: TrajectoryStep[]): Record<StepFilter, number> {
  const counts: Record<StepFilter, number> = { errors: 0, tools: 0, model: 0, user: 0, other: 0 };
  for (const step of steps) {
    for (const filter of STEP_FILTERS) if (matchesFilter(step, filter)) counts[filter] += 1;
  }
  return counts;
}

/** What the list says when it shows no step: none recorded, or none the search and chip keep. */
export function emptyListNote(
  t: Translator,
  { total, subagentFilter, query }: { total: number; subagentFilter: string; query: string },
): string {
  if (total === 0) return t(subagentFilter ? 'trajectory.noSubagentSteps' : 'trajectory.noSteps');
  return query.trim() === '' ? t('trajectory.noFilterMatch') : t('trajectory.noMatch', { query });
}

/** The chip an overview lane's label applies, for the lanes that have one. */
export function laneFilter(lane: TrajectoryLane): StepFilter | null {
  return lane === 'tools' || lane === 'model' ? lane : null;
}

/**
 * The listed step after (`1`) or before (`-1`) the selected one. A selection
 * the filter hides moves to the nearest listed step past it; without a
 * selection, the first or last listed step.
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
 * Where the selection is among every step, so a step the filter hides still
 * has a place to move on from: -1 without one.
 */
function selectedIndex(all: TrajectoryStep[], selectedKey: string | null): number {
  return selectedKey === null ? -1 : all.findIndex((step) => step.key === selectedKey);
}

/**
 * The next listed failed step after the selection, wrapping past the end. A
 * selection the filter hides counts from its own place.
 */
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
 * The first listed step of the run after (`1`) or before (`-1`) the selected
 * step's run, the selection hidden by the filter or not. Without a selection,
 * the first run or the last.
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
 * A step's key without its turn's job id, which the run number in the address
 * already names: `tool:<job>:1:toolu_x` reads `tool:1:toolu_x`.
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

/** Whether a fragment names a step, so it is this page's to replace or clear. */
export function isStepAnchor(hash: string): boolean {
  return ANCHOR.test(hash);
}

/** The step a fragment names, among `steps`, or undefined when none of them is it. */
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

/** A step's address: this page, with its query, and the step's fragment. */
export function stepLink(step: Pick<TrajectoryStep, 'key' | 'jobId' | 'turnNo'>): string {
  const { origin, pathname, search } = window.location;
  return `${origin}${pathname}${search}#${stepAnchor(step)}`;
}

/**
 * What `c` copies: the step's stored records, one JSON object per line, as the
 * Raw tab's Copy all does. A prompt recorded on the run has no record, so its
 * text is copied.
 */
export function stepCopyText(step: TrajectoryStep): string {
  if (step.sourceEvents.length === 0) return step.inputText ?? step.detail;
  return step.sourceEvents.map((event) => JSON.stringify(event)).join('\n');
}
