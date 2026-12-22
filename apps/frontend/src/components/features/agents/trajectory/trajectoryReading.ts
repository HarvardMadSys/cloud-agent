// The arithmetic behind the step list's reading position (`useTrajectoryScroll`):
// whether it is at its end, which row is at its top, and which steps are new.

import { stepKeyOf, type TodoSection } from './planSections';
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

/**
 * Whether the view moved up only because the list got shorter than where it
 * stood: the browser takes it to the new end, and no reader asked for that.
 */
export function clampedToEnd(seen: ListEnd | null, now: ListEnd): boolean {
  return seen !== null && now.max < seen.max && now.top < seen.top && atListEnd(now);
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
 * The place to hold once sections opened or folded: `place` itself while the
 * list still draws it (`drawn` holds the keys of its rows and sections), the
 * header of the section its row is now folded into, or the row's own step for
 * `shownAnchor` to look past.
 */
export function sectionAnchor(
  place: RowPlace | null,
  drawn: ReadonlySet<string>,
  sectionOf: ReadonlyMap<string, TodoSection>,
): RowPlace | null {
  if (place === null || drawn.has(place.key)) return place;
  const key = stepKeyOf(place.key);
  const section = sectionOf.get(key);
  return section && drawn.has(section.key)
    ? { key: section.key, offset: Math.max(0, place.offset) }
    : { key, offset: place.offset };
}

/**
 * Which steps are news to the reader. The sets hold `identityOf`, and a step
 * the list leaves out for now keeps its place in them.
 */
export interface StepNews {
  /** Steps the reader has been past, or that were there before they looked. */
  seen: ReadonlySet<string>;
  /** Steps that arrived below them since they left the list's end. */
  fresh: ReadonlySet<string>;
  /** Every agent's steps, as last listed. One agent's list leaves them as they were. */
  full: ReadonlySet<string>;
}

export const NO_NEWS: StepNews = { seen: new Set(), fresh: new Set(), full: new Set() };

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
 * while `quiet`: the page is first read, or turns to one agent's steps
 * (`oneAgent`). Back to every agent's, what joined that list's end since it was
 * last shown is news, unless it was read in the one agent's.
 */
export function stepsArrived(
  news: StepNews,
  steps: readonly TrajectoryStep[],
  { quiet, oneAgent }: { quiet: boolean; oneAgent: boolean },
): StepNews {
  const ids = steps.map(identityOf);
  const known = (id: string) => news.seen.has(id) || news.fresh.has(id);
  const last = ids.findLastIndex(oneAgent ? known : (id) => news.full.has(id));
  const full = oneAgent ? news.full : new Set(ids);
  const seen = new Set(news.seen);
  const fresh = new Set(news.fresh);
  ids.forEach((id, index) => {
    if (!known(id)) (quiet || last < 0 || index < last ? seen : fresh).add(id);
  });
  return { seen, fresh, full };
}

/** The news once the reader is at the end of a list that shows `shown`. */
export function stepsSeen(news: StepNews, shown: readonly TrajectoryStep[]): StepNews {
  if (news.fresh.size === 0) return news;
  const here = new Set(shown.map(identityOf));
  return {
    ...news,
    seen: new Set([...news.seen, ...here]),
    fresh: new Set([...news.fresh].filter((id) => !here.has(id))),
  };
}

/** How many of the `listed` steps are news. */
export function newStepCount(news: StepNews, listed: readonly TrajectoryStep[]): number {
  if (news.fresh.size === 0) return 0;
  return listed.filter((step) => news.fresh.has(identityOf(step))).length;
}

/**
 * The keys of the steps that became news between `before` and `after`: what a
 * run added to the end of a list the reader had already read.
 */
export function arrivedStepKeys(
  before: StepNews,
  after: StepNews,
  steps: readonly TrajectoryStep[],
): string[] {
  if (after.fresh.size === 0) return [];
  return steps
    .filter((step) => {
      const id = identityOf(step);
      return after.fresh.has(id) && !before.fresh.has(id);
    })
    .map((step) => step.key);
}
