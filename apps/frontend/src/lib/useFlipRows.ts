'use client';

import { useLayoutEffect, type RefObject } from 'react';
import { inertCopy, isInertCopy } from '@/lib/exitGhost';
import {
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_SMOOTH_MS,
  UI_EASE,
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
 * moves carries its tasks and they do not move a second time.
 *
 * The list is watched for changes to its elements, not to React's state: the
 * rows are drawn by several components that read on their own, and whichever
 * of them changes the list, the positions before it are the ones kept from the
 * change before. Positions are read from the layout (`offsetTop`), which a row
 * still sliding does not disturb, so a second change turns each row from
 * where it is drawn.
 *
 * Nothing moves on the first draw, when most of the list changes at once
 * (another grouping, a search), with reduced motion, or for a row whose menu
 * is open: that menu is placed against the window, and a transform on its row
 * would carry it along. The slide leaves no transform behind for the same
 * reason.
 */
export const FLIP_KEY = 'data-flip-key';

/** More rows than this moving at once is another list, not a change to this one. */
const MOST_MOVED = 40;
/** At most this many rows fade in or out in one change. */
const MOST_ARRIVING = 3;
/** A list longer than this is not measured on every change. */
const MOST_ROWS = 400;

interface Place {
  element: HTMLElement;
  /** The row that holds this one, if any. */
  inside: string | null;
  /** From the list's top, and from the top of the row that holds it. */
  top: number;
  within: number;
  left: number;
  width: number;
}

/** `element`'s top and left in `root`, from the layout, or null if it is not laid out in it. */
function offsetIn(root: HTMLElement, element: HTMLElement) {
  let top = 0;
  let left = 0;
  let node: HTMLElement | null = element;
  while (node && node !== root) {
    top += node.offsetTop;
    left += node.offsetLeft;
    node = node.offsetParent as HTMLElement | null;
  }
  return node === root ? { top, left } : null;
}

function read(root: HTMLElement): Map<string, Place> | null {
  const rows = root.querySelectorAll<HTMLElement>(`[${FLIP_KEY}]`);
  if (rows.length > MOST_ROWS) return null;
  const places = new Map<string, Place>();
  for (const element of rows) {
    if (element.closest('[data-exit-ghost]')) continue;
    const at = offsetIn(root, element);
    if (!at) continue;
    const holder = element.parentElement?.closest<HTMLElement>(`[${FLIP_KEY}]`) ?? null;
    const holderAt = holder ? offsetIn(root, holder) : null;
    places.set(element.getAttribute(FLIP_KEY) ?? '', {
      element,
      inside: holder?.getAttribute(FLIP_KEY) ?? null,
      top: at.top,
      within: at.top - (holderAt?.top ?? 0),
      left: at.left,
      width: element.offsetWidth,
    });
  }
  return places;
}

/** How far a row still sliding is drawn from where it is laid out. */
function drawnShift(element: HTMLElement, sliding: WeakMap<HTMLElement, Animation>): number {
  if (sliding.get(element)?.playState !== 'running') return 0;
  const transform = getComputedStyle(element).transform;
  if (!transform || transform === 'none' || typeof DOMMatrixReadOnly === 'undefined') return 0;
  return new DOMMatrixReadOnly(transform).f;
}

/** Whether a menu opened from inside `element` is on screen. */
function menuOpen(element: HTMLElement): boolean {
  return element.querySelector('[aria-haspopup][aria-expanded="true"]') !== null;
}

/** Whether anything but this hook's own copies came or went. */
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
function changes(
  was: Map<string, Place>,
  after: Map<string, Place>,
  sliding: WeakMap<HTMLElement, Animation>,
) {
  const moves: [HTMLElement, number][] = [];
  const fresh: HTMLElement[] = [];
  for (const [key, now] of after) {
    const old = was.get(key);
    if (!old) {
      fresh.push(now.element);
      continue;
    }
    // A row that kept its holder is followed inside it; one that changed
    // holder (a task pinned out of its project) is followed across the list.
    const moved = old.inside === now.inside ? old.within - now.within : old.top - now.top;
    const shift = old.element === now.element ? drawnShift(now.element, sliding) : 0;
    if (Math.abs(moved + shift) >= 1) moves.push([now.element, moved + shift]);
  }
  const joined = fresh.filter(
    (element) => !fresh.some((other) => other !== element && other.contains(element)),
  );
  return { moves, joined };
}

/** The rows a change took out of the list, which are nowhere in it now. */
function rowsLeft(
  records: MutationRecord[],
  was: Map<string, Place>,
  after: Map<string, Place>,
): HTMLElement[] {
  return records
    .flatMap((record) => [...record.removedNodes])
    .filter((node): node is HTMLElement => node instanceof HTMLElement)
    .filter((node) => {
      const key = node.getAttribute(FLIP_KEY);
      return key !== null && !after.has(key) && was.has(key);
    });
}

function arrive(element: HTMLElement) {
  element.animate([{ opacity: 0 }, { opacity: 1 }], {
    duration: UI_DURATION_ENTER_MS,
    easing: UI_EASE,
  });
}

export function useFlipRows(list: RefObject<HTMLElement | null>, enabled = true) {
  useLayoutEffect(() => {
    const root = list.current;
    if (!root || !enabled || typeof MutationObserver === 'undefined') return;
    let before = read(root);
    const sliding = new WeakMap<HTMLElement, Animation>();

    const slide = (element: HTMLElement, from: number) => {
      sliding.get(element)?.cancel();
      const animation = element.animate(
        [{ transform: `translateY(${from}px)` }, { transform: 'translateY(0)' }],
        { duration: UI_DURATION_SMOOTH_MS, easing: UI_SPRING_SMOOTH, fill: 'none' },
      );
      sliding.set(element, animation);
    };

    /** Draws a row that left the list where it was, fading out over the rows closing in. */
    const leave = (row: HTMLElement, was: Place) => {
      const ghost = inertCopy(row);
      ghost.removeAttribute(FLIP_KEY);
      for (const inner of ghost.querySelectorAll(`[${FLIP_KEY}]`)) inner.removeAttribute(FLIP_KEY);
      Object.assign(ghost.style, {
        position: 'absolute',
        top: `${was.top}px`,
        left: `${was.left}px`,
        width: `${was.width}px`,
        margin: '0',
      });
      root.append(ghost);
      const remove = () => ghost.remove();
      ghost
        .animate([{ opacity: 1 }, { opacity: 0 }], {
          duration: UI_DURATION_EXIT_MS,
          easing: UI_EASE,
          fill: 'forwards',
        })
        .finished.then(remove, remove);
    };

    const follow = (records: MutationRecord[]) => {
      if (!realChange(records)) return;
      const after = read(root);
      const was = before;
      before = after;
      if (!after || !was || was.size === 0 || !motionAllowed(root)) return;
      // A list that is not on screen (a collapsed sidebar) has nothing to show.
      if (root.offsetParent === null) return;

      const { moves, joined } = changes(was, after, sliding);
      if (moves.length > MOST_MOVED) return;
      for (const [element, from] of moves) {
        if (!menuOpen(element)) slide(element, from);
      }
      if (joined.length <= MOST_ARRIVING) joined.forEach(arrive);
      const left = rowsLeft(records, was, after);
      if (left.length <= MOST_ARRIVING) {
        for (const row of left) leave(row, was.get(row.getAttribute(FLIP_KEY) ?? '')!);
      }
    };

    const observer = new MutationObserver(follow);
    observer.observe(root, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [list, enabled]);
}
