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
 * How many of the `listed` steps come after the step `key`, or null when it is
 * not among `steps` any more, as when the list was narrowed to a subagent.
 */
export function stepsAfter(
  steps: readonly TrajectoryStep[],
  listed: readonly TrajectoryStep[],
  key: string | null,
): number | null {
  const at = steps.findLastIndex((step) => step.key === key);
  if (at < 0) return null;
  const later = new Set(steps.slice(at + 1).map((step) => step.key));
  return listed.filter((step) => later.has(step.key)).length;
}
