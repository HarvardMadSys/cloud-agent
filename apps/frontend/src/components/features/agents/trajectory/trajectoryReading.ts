// The arithmetic behind the step list's reading position (`useTrajectoryScroll`).

import { END_SLACK_PX, isAtEnd, type ScrollEnd } from '@/lib/scroll';
import { stepKeyOf, type TodoSection } from './planSections';
import type { TrajectoryStep } from './trajectorySteps';

/** A row and its distance below the list's sticky header. */
export interface RowPlace {
  key: string;
  offset: number;
}

/**
 * Whether the view was scrolled away from the end since it was last `seen` there. Steps added
 * below, or a list that got shorter, are not a scroll away.
 */
export function leftListEnd(seen: ScrollEnd | null, now: ScrollEnd): boolean {
  if (seen === null) return false;
  return now.top < Math.min(seen.max, now.max) - END_SLACK_PX;
}

/**
 * Whether the view moved up only because the list got shorter: the browser takes it to the new
 * end.
 */
export function clampedToEnd(seen: ScrollEnd | null, now: ScrollEnd): boolean {
  return seen !== null && now.max < seen.max && now.top < seen.top && isAtEnd(now);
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
 * The row to hold after the list changed: the one at `place`, or, when a filter now leaves it out,
 * the next step the list shows.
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
 * The place to hold once sections opened or folded: `place` itself while the list still draws it,
 * the header of the section its row is now folded into, or the row's own step for `shownAnchor` to
 * look past.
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
 * Which steps are news to the reader, by key. A step the list leaves out for now keeps its place in
 * the sets.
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
 * The news after `steps` changed: the steps that joined the list's end. Steps that joined further
 * up, such as those a fork inherited, are not news. Nothing is while `quiet`: the page is first
 * read, or turns to one agent's steps (`oneAgent`).
 */
export function stepsArrived(
  news: StepNews,
  steps: readonly TrajectoryStep[],
  { quiet, oneAgent }: { quiet: boolean; oneAgent: boolean },
): StepNews {
  const keys = steps.map((step) => step.key);
  const known = (key: string) => news.seen.has(key) || news.fresh.has(key);
  const last = keys.findLastIndex(oneAgent ? known : (key) => news.full.has(key));
  const full = oneAgent ? news.full : new Set(keys);
  const seen = new Set(news.seen);
  const fresh = new Set(news.fresh);
  keys.forEach((key, index) => {
    if (!known(key)) (quiet || last < 0 || index < last ? seen : fresh).add(key);
  });
  return { seen, fresh, full };
}

/** The news once the reader is at the end of a list that shows `shown`. */
export function stepsSeen(news: StepNews, shown: readonly TrajectoryStep[]): StepNews {
  if (news.fresh.size === 0) return news;
  const here = new Set(shown.map((step) => step.key));
  return {
    ...news,
    seen: new Set([...news.seen, ...here]),
    fresh: new Set([...news.fresh].filter((key) => !here.has(key))),
  };
}

export function newStepCount(news: StepNews, listed: readonly TrajectoryStep[]): number {
  if (news.fresh.size === 0) return 0;
  return listed.filter((step) => news.fresh.has(step.key)).length;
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
    .map((step) => step.key)
    .filter((key) => after.fresh.has(key) && !before.fresh.has(key));
}
