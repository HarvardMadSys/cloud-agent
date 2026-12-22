'use client';

import { useLayoutEffect, type RefObject } from 'react';
import { isInertCopy } from '@/lib/exitGhost';
import { arriveInPlace, leaveInPlace, placeIn, type PlaceIn } from '@/lib/inPlace';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_SMOOTH_MS,
  UI_SHIFT_SM_PX,
  UI_SPRING_SMOOTH,
} from '@/lib/motion';

/**
 * Rows of a list that change place slide to where they now are, in place of
 * jumping there: a task that is pinned travels up to the pinned rows, the rows
 * under an archived one close the gap, a dragged project settles where it was
 * dropped. A row that joins fades in, and one that leaves fades out where it
 * was.
 *
 * A row says which it is with `data-flip-key`, and may hold rows of its own (a
 * project and its tasks): those are followed inside it, so a project that
 * moves carries its tasks and they do not move a second time. Rows that a
 * heading opens and closes together are in an element with `data-flip-group`:
 * however many they are, they fade as one, and the rows below them move. A row
 * that another row folds away names it in `data-flip-under`: what one fold
 * hides or shows fades too, however many rows that is.
 *
 * The list is watched for changes to its elements, not to React's state: the
 * rows are drawn by several components that read on their own, and whichever
 * of them changes the list, the positions before it are the ones kept from the
 * change before. Positions are read from the layout (`offsetTop`), which a row
 * still sliding does not disturb, so a second change turns each row from
 * where it is drawn.
 *
 * A list that gets shorter while it is scrolled to its end is pulled down by
 * the browser, headings and all. What the reader sees then slides down with it.
 *
 * Nothing moves on the first draw, when most of the list changes at once
 * (another grouping, a search), with reduced motion, or for a row whose menu
 * is open: that menu is placed against the window, and a transform on its row
 * would carry it along. The slide leaves no transform behind for the same
 * reason, and ends at once under a menu about to open. With reduced motion a
 * group still fades.
 */
export const FLIP_KEY = 'data-flip-key';
export const FLIP_GROUP = 'data-flip-group';
export const FLIP_UNDER = 'data-flip-under';

/** More rows than this moving at once is another list, not a change to this one. */
const MOST_MOVED = 40;
/** At most this many rows fade in or out in one change, besides a group's or a fold's. */
const MOST_ARRIVING = 3;
/** A list longer than this is not measured on every change. */
const MOST_ROWS = 400;

interface Place extends PlaceIn {
  element: HTMLElement;
  /** The row that holds this one, if any. */
  inside: string | null;
  /** The group that holds this row, if any. */
  group: string | null;
  /** The row whose fold hides this one, if any. */
  under: string | null;
  /** From the top of the row that holds it. */
  within: number;
  height: number;
}

type Places = Map<string, Place>;

/** Where the rows and the groups of a list are. */
interface Reading {
  rows: Places;
  groups: Places;
}

function placesOf(root: HTMLElement, attribute: string): Places {
  const places: Places = new Map();
  for (const element of root.querySelectorAll<HTMLElement>(`[${attribute}]`)) {
    if (element.closest('[data-exit-ghost]')) continue;
    const at = placeIn(root, element);
    if (!at) continue;
    const holder = element.parentElement?.closest<HTMLElement>(`[${FLIP_KEY}]`) ?? null;
    const holderAt = holder ? placeIn(root, holder) : null;
    const group = element.parentElement?.closest(`[${FLIP_GROUP}]`);
    places.set(element.getAttribute(attribute) ?? '', {
      ...at,
      element,
      inside: holder?.getAttribute(FLIP_KEY) ?? null,
      group: group?.getAttribute(FLIP_GROUP) ?? null,
      under: element.getAttribute(FLIP_UNDER),
      within: at.top - (holderAt?.top ?? 0),
      height: element.offsetHeight,
    });
  }
  return places;
}

function read(root: HTMLElement): Reading | null {
  if (root.querySelectorAll(`[${FLIP_KEY}]`).length > MOST_ROWS) return null;
  return { rows: placesOf(root, FLIP_KEY), groups: placesOf(root, FLIP_GROUP) };
}

/** How far a row still sliding is drawn from where it is laid out. */
function drawnShift(element: HTMLElement, sliding: Map<HTMLElement, Animation>): number {
  if (sliding.get(element)?.playState !== 'running') return 0;
  const transform = getComputedStyle(element).transform;
  if (!transform || transform === 'none' || typeof DOMMatrixReadOnly === 'undefined') return 0;
  return new DOMMatrixReadOnly(transform).f;
}

/** Whether a menu opened from inside `element` is on screen. */
function menuOpen(element: HTMLElement): boolean {
  return element.querySelector('[aria-haspopup][aria-expanded="true"]') !== null;
}

/** Whether anything but the copies of what left came or went. */
function realChange(records: MutationRecord[]): boolean {
  return records.some((record) =>
    [...record.addedNodes, ...record.removedNodes].some(
      (node) => !(node instanceof Element) || !isInertCopy(node),
    ),
  );
}

/**
 * The rows that are somewhere else than they were, each with how far above
 * (negative) or below its new place it is drawn now, and the rows that are
 * new, leaving out those inside another new row, which arrive with it.
 */
function changes(was: Places, now: Places, sliding: Map<HTMLElement, Animation>) {
  const moves = new Map<HTMLElement, number>();
  const fresh: Place[] = [];
  for (const [key, place] of now) {
    const old = was.get(key);
    if (!old) {
      fresh.push(place);
      continue;
    }
    // A row that kept its holder is followed inside it; one that changed
    // holder (a task pinned out of its project) is followed across the list.
    const moved = old.inside === place.inside ? old.within - place.within : old.top - place.top;
    const shift = old.element === place.element ? drawnShift(place.element, sliding) : 0;
    if (Math.abs(moved + shift) >= 1) moves.set(place.element, moved + shift);
  }
  const joined = fresh.filter(
    ({ element }) =>
      !fresh.some((other) => other.element !== element && other.element.contains(element)),
  );
  return { moves, joined };
}

/** Something that left the list: its key, the element, and where it was. */
type Left = [key: string, element: HTMLElement, place: Place];

/** What a change took out of the list, by the key in `attribute`, which is nowhere in it now. */
function gone(records: MutationRecord[], attribute: string, was: Places, now: Places) {
  return records
    .flatMap((record) => [...record.removedNodes])
    .flatMap((node): Left[] => {
      if (!(node instanceof HTMLElement)) return [];
      const key = node.getAttribute(attribute);
      const place = key === null ? undefined : was.get(key);
      return key === null || !place || now.has(key) ? [] : [[key, node, place]];
    });
}

/** The groups a change opened in rows that were there before it. */
function opened(was: Reading, now: Reading): [string, Place][] {
  return [...now.groups].filter(
    ([key, { inside }]) => !was.groups.has(key) && (inside === null || was.rows.has(inside)),
  );
}

/**
 * Whether `joined` have loaded into one group that was open: it was empty, or
 * held the open task's row alone, and that row is still in it.
 */
function fillGroup(joined: Place[], was: Reading, now: Reading): boolean {
  const group = joined[0]?.group ?? null;
  if (group === null || !was.groups.has(group)) return false;
  if (joined.some((place) => place.group !== group)) return false;
  const held = [...was.rows].filter(([, place]) => place.group === group);
  return held.length <= 1 && held.every(([key]) => now.rows.get(key)?.group === group);
}

/**
 * How far the browser pulled the list down because it became too short for
 * where it was scrolled to (`scrolled`); 0 where it did not, or where that is
 * further than the reader could follow.
 */
function pulledDown(root: HTMLElement, scrolled: number): number {
  const by = scrolled - root.scrollTop;
  const atEnd = root.scrollTop + root.clientHeight >= root.scrollHeight - 1;
  return by >= 1 && atEnd && by <= root.clientHeight ? by : 0;
}

/**
 * Where a row `from` px off its place starts its slide, given what is on
 * screen: just past the edge at the furthest, and null if it is seen neither
 * where it was nor where it goes.
 */
function startInView(root: HTMLElement, place: Place, from: number): number | null {
  const top = root.scrollTop - place.height;
  const bottom = root.scrollTop + root.clientHeight;
  const seen = (at: number) => at > top && at < bottom;
  if (root.clientHeight === 0) return from;
  if (!seen(place.top) && !seen(place.top + from)) return null;
  return Math.max(top, Math.min(place.top + from, bottom)) - place.top;
}

/**
 * Of the `moves` of whole rows, only those the reader sees, from within the
 * view. A list `pulled` down is about to slide with everything in it, so what
 * is on screen is worked out with that and a row not seen is held against it.
 */
function keepInView(
  root: HTMLElement,
  rows: Places,
  moves: Map<HTMLElement, number>,
  pulled: number,
) {
  for (const place of rows.values()) {
    const from = moves.get(place.element);
    if (from === undefined || place.inside !== null) continue;
    const start = startInView(root, place, from - pulled);
    if (start === null && !pulled) moves.delete(place.element);
    else moves.set(place.element, (start ?? 0) + pulled);
  }
}

/**
 * Whether `places`, some of the rows in `all`, came or went with the fold of
 * one row: each hangs, through others of them or not, from the same row, and
 * that one was there and still is.
 */
function oneFold(places: Place[], all: Places, was: Reading, now: Reading): boolean {
  const tops = places.map(({ under }) => {
    let top = under;
    while (top !== null && !(was.rows.has(top) && now.rows.has(top))) {
      top = all.get(top)?.under ?? null;
    }
    return top;
  });
  return tops.length > 0 && tops[0] !== null && tops.every((top) => top === tops[0]);
}

/** The rows of `joined` to fade in by themselves: none when another list has come. */
function arriving(
  joined: Place[],
  was: Reading,
  now: Reading,
  open: [string, Place][] | null,
): Place[] {
  const alone = joined.filter(
    ({ element }) => !open?.some(([, group]) => group.element.contains(element)),
  );
  const together =
    alone.length <= MOST_ARRIVING ||
    fillGroup(alone, was, now) ||
    oneFold(alone, now.rows, was, now);
  return together ? alone : [];
}

/** The rows of `left` to fade out by themselves, as `arriving` has it. */
function departing(left: Left[], was: Reading, now: Reading): Left[] {
  const places = left.map(([, , place]) => place);
  return left.length <= MOST_ARRIVING || oneFold(places, was.rows, was, now) ? left : [];
}

export function useFlipRows(list: RefObject<HTMLElement | null>, enabled = true) {
  useLayoutEffect(() => {
    const root = list.current;
    if (!root || !enabled || typeof MutationObserver === 'undefined') return;
    let before = read(root);
    // Kept here because by the time a change is seen the browser may have
    // moved a list that became too short for it.
    let scrolled = root.scrollTop;
    const sliding = new Map<HTMLElement, Animation>();

    const slide = (element: HTMLElement, from: number) => {
      sliding.get(element)?.cancel();
      const animation = element.animate(
        [{ transform: `translateY(${from}px)` }, { transform: 'translateY(0)' }],
        { duration: UI_DURATION_SMOOTH_MS, easing: UI_SPRING_SMOOTH, fill: 'none' },
      );
      sliding.set(element, animation);
      const done = () => {
        if (sliding.get(element) === animation) sliding.delete(element);
      };
      animation.finished.then(done, done);
    };

    /** Draws what left the list where it was, fading out over the rows closing in. */
    const leave = (key: string, element: HTMLElement, place: Place, pulled: number) => {
      const copy = leaveInPlace(element, root, key, {
        place: { ...place, top: place.top - pulled },
      });
      if (!copy) return;
      for (const part of [copy, ...copy.querySelectorAll(`[${FLIP_KEY}], [${FLIP_GROUP}]`)]) {
        part.removeAttribute(FLIP_KEY);
        part.removeAttribute(FLIP_GROUP);
      }
    };

    /** Slides the rows a change moved, and fades the ones that came or went by themselves. */
    const move = (
      records: MutationRecord[],
      was: Reading,
      now: Reading,
      { pulled, toggled }: { pulled: number; toggled: [string, Place][] | null },
    ) => {
      const { moves, joined } = changes(was.rows, now.rows, sliding);
      // A heading that opens or closes its rows moves every row below it, so
      // only those in view are followed then.
      if (!toggled && moves.size > MOST_MOVED) return;
      if (toggled) keepInView(root, now.rows, moves, pulled);
      for (const child of pulled ? root.children : []) {
        if (!(child instanceof HTMLElement) || isInertCopy(child)) continue;
        moves.set(child, (moves.get(child) ?? drawnShift(child, sliding)) - pulled);
      }
      for (const [element, from] of moves) {
        if (!menuOpen(element)) slide(element, from);
      }
      for (const { element } of arriving(joined, was, now, toggled)) {
        arriveInPlace(element, root, element.getAttribute(FLIP_KEY) ?? '', 0);
      }
      const left = gone(records, FLIP_KEY, was.rows, now.rows);
      for (const [key, element, place] of departing(left, was, now)) {
        leave(key, element, place, pulled);
      }
    };

    const follow = (records: MutationRecord[]) => {
      if (!realChange(records)) return;
      const now = read(root);
      const was = before;
      const pulled = pulledDown(root, scrolled);
      before = now;
      scrolled = root.scrollTop;
      if (!now || !was || was.rows.size === 0 || !fadeAllowed(root)) return;
      // A list that is not on screen (a collapsed sidebar) has nothing to show.
      if (root.offsetParent === null) return;

      const moves = motionAllowed(root);
      const open = opened(was, now);
      const closed = gone(records, FLIP_GROUP, was.groups, now.groups);
      const few = open.length + closed.length <= MOST_ARRIVING;
      const toggled = few && open.length + closed.length > 0 ? open : null;
      if (moves) move(records, was, now, { pulled, toggled });
      if (!few) return;
      for (const [key, { element }] of open) {
        arriveInPlace(element, root, `group:${key}`, -UI_SHIFT_SM_PX);
      }
      for (const [key, element, place] of closed) {
        leave(`group:${key}`, element, place, moves ? pulled : 0);
      }
    };

    // A menu opened in a row is placed against the window, which a row still
    // sliding is not still enough for.
    const holdStill = (event: Event) => {
      const target = event.target;
      if (!(target instanceof Element) || !target.closest('[aria-haspopup]')) return;
      for (const animation of root.getAnimations?.({ subtree: true }) ?? []) {
        const moving = (animation.effect as KeyframeEffect | null)?.target;
        if (!moving || moving === target || !moving.contains(target)) continue;
        // A pulse has no end to go to, and moves nothing.
        if (animation.effect?.getComputedTiming().iterations !== Infinity) animation.finish();
      }
    };
    const remember = () => {
      scrolled = root.scrollTop;
    };

    const observer = new MutationObserver(follow);
    observer.observe(root, { childList: true, subtree: true });
    root.addEventListener('scroll', remember, { passive: true });
    root.addEventListener('click', holdStill, true);
    root.addEventListener('keydown', holdStill, true);
    return () => {
      observer.disconnect();
      root.removeEventListener('scroll', remember);
      root.removeEventListener('click', holdStill, true);
      root.removeEventListener('keydown', holdStill, true);
    };
  }, [list, enabled]);
}
