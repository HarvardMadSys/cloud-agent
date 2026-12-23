// How the step list draws a change the reader makes to it: a step filter, or a
// section, a group of calls or an outcome that opens or folds. A row that stays
// slides from where it was drawn to its new place, a row that comes into the
// list fades in, and one that goes fades out where it was.
//
// `lib/glide.ts` does this for a change among a few parts. A step list can hold
// thousands of rows, so here only the rows in view and a screen either side are
// measured, found by their order, and only those the reader sees are moved.

import {
  afterLayout,
  clipWhileMoving,
  crossed,
  fadeAway,
  fadeInPlace,
  glideShift,
  slideFrom,
} from '@/lib/glide';
import { scrollerOf, translationOf } from '@/lib/geometry';
import { fadeAllowed, motionAllowed } from '@/lib/motion';
import { headerBottom } from './listGeometry';

/**
 * On everything the list draws one above the other: steps, headers, notes. One mark for them all,
 * for it is looked up twice in a press, and a choice of nine would take several times as long.
 */
const ROWS = '[data-list-row]';

/** A change laid out later than this after it was noted is not drawn as one. */
const STALE_MS = 400;

interface Span {
  top: number;
  bottom: number;
}

/** A row where it is drawn. */
interface Row extends Span {
  left: number;
  width: number;
  element: HTMLElement;
  /** What it is across the change: its step, section, group or turn, or else the element. */
  key: string | HTMLElement;
}

export interface NotedRows {
  at: number;
  view: Span;
  rows: ReadonlyMap<Row['key'], Row>;
}

const KEYS = ['stepKey', 'sectionKey', 'callGroup', 'turnJob', 'runOutcome'] as const;

function keyOf(node: HTMLElement): Row['key'] {
  const name = KEYS.find((key) => node.dataset[key]);
  return name ? `${name}:${node.dataset[name]}` : node;
}

/** The box a row's button fills, which carries its guide line and its fade. */
function frameOf(node: HTMLElement): HTMLElement {
  const framed = node.dataset.stepKey !== undefined || node.dataset.callGroup !== undefined;
  return framed && node.parentElement ? node.parentElement : node;
}

/** The rows of `list` that reach into `span`, in order. */
function rowsIn(list: HTMLElement, span: Span): Row[] {
  const nodes = list.querySelectorAll<HTMLElement>(ROWS);
  // Searched by where they are laid out: rows under way may be out of order.
  const bottomOf = (node: HTMLElement) => node.getBoundingClientRect().bottom - glideShift(node);
  let low = 0;
  let high = nodes.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (bottomOf(nodes[middle]) <= span.top) low = middle + 1;
    else high = middle;
  }
  const rows: Row[] = [];
  for (let at = low; at < nodes.length; at += 1) {
    const element = frameOf(nodes[at]);
    const { top, bottom, left, width } = element.getBoundingClientRect();
    if (top - glideShift(element) >= span.bottom) break;
    if (bottom > top) rows.push({ element, key: keyOf(nodes[at]), top, bottom, left, width });
  }
  return rows;
}

export interface MovingRows {
  list: HTMLElement;
  /**
   * Where a row that left is drawn while it fades: an element beside the list
   * with a layout of its own, so that the copies do not lay the list out again.
   */
  exits: HTMLElement | null;
}

function sees(view: Span, { top, bottom }: Span): boolean {
  return bottom > view.top && top < view.bottom;
}

/** Between the list's sticky header and the foot of the page. */
function viewOf(list: HTMLElement, scroller: HTMLElement): Span {
  const section = list.closest('section');
  const { top, bottom } = scroller.getBoundingClientRect();
  return { top: section ? headerBottom(section, scroller) : top, bottom };
}

/** Where the rows around the view are drawn, just before the list changes; null if it cannot be. */
export function noteRows(list: HTMLElement | null): NotedRows | null {
  if (!list || !fadeAllowed(list) || typeof ResizeObserver === 'undefined') return null;
  const scroller = scrollerOf(list);
  if (!scroller || scroller.clientHeight === 0 || document.visibilityState === 'hidden')
    return null;
  const view = viewOf(list, scroller);
  const margin = scroller.clientHeight;
  const rows = rowsIn(list, { top: view.top - margin, bottom: view.bottom + margin });
  return { at: performance.now(), view, rows: new Map(rows.map((row) => [row.key, row])) };
}

function boxOf({ top, bottom, left, width }: Span & Pick<Row, 'left' | 'width'>) {
  return { top, left, width, height: bottom - top };
}
type Box = ReturnType<typeof boxOf>;

interface Slide {
  element: HTMLElement;
  /** Where it is laid out. */
  to: Box;
  /** From how far below that. */
  by: number;
}

/**
 * A row that also changed its height slides by the edge that moved less: a card
 * folded with a button at its end keeps that end, and the button, in place.
 */
function slideOf(was: Row, now: Row): Slide {
  const shift = translationOf(now.element).y;
  const top = now.top - shift;
  const [above, below] = [was.top - top, was.bottom - (now.bottom - shift)];
  const by = Math.abs(below) < Math.abs(above) ? below : above;
  return { element: now.element, to: { ...boxOf(now), top }, by };
}

/**
 * Sorts the rows now in view: those that slide, and those that arrive. A row
 * that was out of view slides only when it comes along with its neighbours. One
 * from anywhere else would cross the whole view, so it fades in at its place.
 */
function sortRows(now: readonly Row[], noted: NotedRows): { slides: Slide[]; fresh: Row[] } {
  const known = now.map((row) => {
    const was = noted.rows.get(row.key);
    return was ? { ...slideOf(was, row), seen: sees(noted.view, was) } : null;
  });
  const near = (at: number): number | undefined => {
    for (let away = 1; away < known.length; away += 1) {
      const next = [known[at - away], known[at + away]].find((slide) => slide?.seen);
      if (next) return next.by;
    }
    return undefined;
  };
  const slides: Slide[] = [];
  const fresh: Row[] = [];
  now.forEach((row, at) => {
    const slide = known[at];
    if (slide && (slide.seen || Math.abs(slide.by - (near(at) ?? Infinity)) < 1))
      slides.push(slide);
    else fresh.push(row);
  });
  return { slides, fresh };
}

/**
 * A section whose rows all move alike moves as one, so its guide line goes with
 * them. Not one with a row still on its way from an earlier change.
 */
function togetherBySection(slides: readonly Slide[], fresh: readonly Row[]): Slide[] {
  const sectionOf = (element: HTMLElement) => element.closest<HTMLElement>('[data-section]');
  const mixed = new Set(fresh.map((row) => sectionOf(row.element)));
  const sections = new Map<HTMLElement, Slide[]>();
  for (const slide of slides) {
    const section = sectionOf(slide.element);
    if (section && !mixed.has(section)) {
      sections.set(section, [...(sections.get(section) ?? []), slide]);
    }
  }
  const whole = new Map<HTMLElement, Slide>();
  for (const [section, [first, ...rest]] of sections) {
    const alike = rest.every(({ by }) => Math.abs(by - first.by) < 1);
    const atRest = [first, ...rest].every(({ element }) => translationOf(element).y === 0);
    if (alike && atRest) {
      // Its own box: it carries its header and the rows out of view along.
      const shift = translationOf(section).y;
      const { top, left, width, height } = section.getBoundingClientRect();
      const to = { top: top - shift, left, width, height };
      whole.set(section, { element: section, to, by: first.by + shift });
    }
  }
  const alone = slides.filter(({ element }) => !whole.has(sectionOf(element) ?? element));
  return [...alone, ...whole.values()];
}

/** What stood in view and is not there now: gone from the list, or pushed out of view. */
function rowsAway(now: readonly Row[], { rows, view }: NotedRows) {
  const here = new Set(now.map((row) => row.key));
  const gone: Row[] = [];
  const pushed: Slide[] = [];
  for (const was of rows.values()) {
    if (here.has(was.key) || !sees(view, was)) continue;
    if (!was.element.isConnected) gone.push(was);
    else {
      const { top, bottom, left, width } = was.element.getBoundingClientRect();
      pushed.push(slideOf(was, { ...was, top, bottom, left, width }));
    }
  }
  return { gone, pushed };
}

function play({ list, exits }: MovingRows, noted: NotedRows) {
  const scroller = scrollerOf(list);
  if (!scroller || !list.isConnected || performance.now() - noted.at > STALE_MS) return;
  // Everything is read before anything is set moving: a read after each would
  // have the browser work out the whole list again for every row.
  const now = rowsIn(list, viewOf(list, scroller));
  const { slides, fresh } = sortRows(now, noted);
  const { gone, pushed } = rowsAway(now, noted);
  // One already on its way to the same place goes on.
  const moves = togetherBySection([...slides, ...pushed], fresh).filter(
    ({ element, by }) => Math.abs(by - translationOf(element).y) >= 1,
  );
  const page = scroller.getBoundingClientRect();

  for (const row of fresh) fadeInPlace(row.element, crossed(boxOf(row), moves));
  if (!motionAllowed(list)) return;
  for (const { element, by } of moves) slideFrom(element, by);
  let root: HTMLElement = list;
  while (root.parentElement && root.parentElement !== scroller) root = root.parentElement;
  clipWhileMoving(root, moves);
  if (!gone.length || !exits) return;
  const boxes = gone.map((row) => ({ element: row.element, box: boxOf(row) }));
  const { top, bottom } = noted.view;
  fadeAway(boxes, exits, { top, left: page.left, width: page.width, height: bottom - top });
}

/** Draws the change made since `noted`, once it is laid out and before it is painted. */
export function moveRows(rows: MovingRows, noted: NotedRows, done: () => void) {
  // The scroll that holds the reader's place is written first (`useTrajectoryScroll`).
  afterLayout(rows.list, () => {
    done();
    play(rows, noted);
  });
}
