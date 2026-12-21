// The arithmetic behind the step list's reading position (`useTrajectoryScroll`):
// whether it is at its end, which row is at its top, and which steps are new.

import type { TrajectoryStep } from './trajectorySteps';

/** Slack for sub-pixel layout rounding when asking whether the end is reached. */
const END_SLACK_PX = 2;

/** A scroll offset and the largest one the layout allowed. */
export interface ListEnd {
  top: number;
  max: number;
}

/** A row and its distance below the list's sticky header. */
export interface RowPlace {
  key: string;
  offset: number;
}

export function atListEnd({ top, max }: ListEnd): boolean {
  return top >= max - END_SLACK_PX;
}

/**
 * Whether the view was scrolled away from the end since it was last `seen`
 * there. Steps added below leave the offset where the end was, and a list that
 * got shorter leaves it at the new end; neither is a scroll away.
 */
export function leftListEnd(seen: ListEnd | null, now: ListEnd): boolean {
  if (seen === null) return false;
  return now.top < Math.min(seen.max, now.max) - END_SLACK_PX;
}

/** The first of `count` rows, in order down the page, that ends below `edge`. */
export function topRowIndex(
  count: number,
  bottomOf: (index: number) => number,
  edge: number,
): number {
  let low = 0;
  let high = count;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (bottomOf(middle) > edge + 1) high = middle;
    else low = middle + 1;
  }
  return low;
}

/**
 * The row to hold after the list changed: the one at `place`, or, when a filter
 * now leaves it out, the next step the list shows.
 */
export function shownAnchor(
  place: RowPlace | null,
  steps: readonly TrajectoryStep[],
  shown: readonly TrajectoryStep[],
): RowPlace | null {
  if (place === null) return null;
  const from = steps.findIndex((step) => step.key === place.key);
  if (from < 0) return null;
  const kept = new Set(shown.map((step) => step.key));
  const next = steps.slice(from).find((step) => kept.has(step.key));
  return next ? { key: next.key, offset: place.offset } : null;
}

/**
 * Which steps are news to the reader. Both sets hold `identityOf`, and a step
 * the list leaves out for now keeps its place in them.
 */
export interface StepNews {
  /** Steps the reader has been past, or that were there before they looked. */
  seen: ReadonlySet<string>;
  /** Steps that arrived below them since they left the list's end. */
  fresh: ReadonlySet<string>;
}

export const NO_NEWS: StepNews = { seen: new Set(), fresh: new Set() };

/**
 * What a step is known by. An answer's key changes when its complete message
 * takes the place of the streamed pieces; its first record stays the same.
 */
function identityOf(step: TrajectoryStep): string {
  const first = step.kind === 'assistant' ? step.sourceEvents[0] : undefined;
  return first ? `record:${first.id}` : step.key;
}

/**
 * The news after `steps` changed: the steps that joined the list's end. Steps
 * that joined further up, such as those a fork inherited, are not news, and
 * neither is a list with no step in common with what was known. Nothing is
 * while `quiet`: the page is first read, or shows another agent's steps.
 */
export function stepsArrived(
  news: StepNews,
  steps: readonly TrajectoryStep[],
  quiet: boolean,
): StepNews {
  const ids = steps.map(identityOf);
  const known = (id: string) => news.seen.has(id) || news.fresh.has(id);
  const last = ids.findLastIndex(known);
  const added = ids.map((id, index) => ({ id, index })).filter(({ id }) => !known(id));
  if (added.length === 0) return news;
  const seen = new Set(news.seen);
  const fresh = new Set(news.fresh);
  for (const { id, index } of added) (quiet || last < 0 || index < last ? seen : fresh).add(id);
  return { seen, fresh };
}

/** The news once the reader is at the end of `steps`. */
export function stepsSeen(news: StepNews, steps: readonly TrajectoryStep[]): StepNews {
  if (news.fresh.size === 0) return news;
  const ids = steps.map(identityOf);
  const here = new Set(ids);
  return {
    seen: new Set([...news.seen, ...ids]),
    fresh: new Set([...news.fresh].filter((id) => !here.has(id))),
  };
}

/** How many of the `listed` steps are news. */
export function newStepCount(news: StepNews, listed: readonly TrajectoryStep[]): number {
  if (news.fresh.size === 0) return 0;
  return listed.filter((step) => news.fresh.has(identityOf(step))).length;
}
