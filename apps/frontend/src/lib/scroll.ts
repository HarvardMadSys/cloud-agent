// Where a scrolling element stands, and when its reader moves it. Shared by everything that follows
// the end of a list or holds the reader's place in one: Chat, a side chat, the Trajectory and the
// subagent boxes.

import { KEYBOARD_INPUT_SELECTOR } from './keyboardShortcuts';

/** Slack for sub-pixel layout rounding when asking whether the end is reached. */
export const END_SLACK_PX = 2;

/**
 * How long after a wheel, touch, scrollbar drag or key a scroll event still counts as the reader's
 * own: long enough for momentum, short enough to exclude a layout-driven scroll.
 */
export const READER_SCROLL_MS = 500;

type Scrolled = Pick<HTMLElement, 'scrollTop' | 'scrollHeight' | 'clientHeight'>;

/** A scroll offset and the largest one the layout allows. */
export interface ScrollEnd {
  top: number;
  max: number;
}

export function clampScrollTop(top: number, maxScroll: number): number {
  if (!Number.isFinite(top)) return 0;
  return Math.min(Math.max(top, 0), Math.max(0, maxScroll));
}

export function maxScrollTop(scrollHeight: number, clientHeight: number): number {
  return Math.max(0, scrollHeight - clientHeight);
}

/**
 * Where `element` is scrolled to and how far it can go. Safari reports the elastic stretch past
 * either end as an offset outside the content; here that is the end itself, so a list pulled past
 * its end is neither scrolled away from it nor due a correction.
 */
export function scrollEndOf({ scrollTop, scrollHeight, clientHeight }: Scrolled): ScrollEnd {
  const max = maxScrollTop(scrollHeight, clientHeight);
  return { top: clampScrollTop(scrollTop, max), max };
}

export function isAtEnd({ top, max }: ScrollEnd): boolean {
  return top >= max - END_SLACK_PX;
}

/**
 * Scrolls `element` to `top`, at once: an animated scroll would race the reader and the output
 * that moves its target. Returns whether it moved, which is when a scroll event follows. A write to
 * where it already stands is left out, since it would cut an elastic stretch short.
 */
export function scrollToOffset(element: HTMLElement, top: number): boolean {
  const from = scrollEndOf(element);
  if (Math.abs(from.top - clampScrollTop(top, from.max)) < 1) return false;
  element.scrollTop = top;
  return true;
}

/** Keys the browser scrolls a focused region with. */
const SCROLL_KEYS = new Set(['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' ']);

/**
 * Calls `onGesture` as the reader is about to scroll `scroller`: a wheel, a touch, a press on its
 * scrollbar or a scroll key outside a text field. A scroll event alone cannot say who caused it.
 */
export function watchReaderScroll(scroller: HTMLElement, onGesture: () => void): () => void {
  const onPointerDown = (event: PointerEvent) => {
    // A press on the scrollbar lands on the scroller itself; pressing content is not scrolling it.
    if (event.target === scroller) onGesture();
  };
  const onKeyDown = (event: KeyboardEvent) => {
    // The arrow keys, Home and End and input-method keys of a field belong to the field.
    const target = event.target instanceof Element ? event.target : null;
    if (target?.closest(KEYBOARD_INPUT_SELECTOR)) return;
    if (SCROLL_KEYS.has(event.key)) onGesture();
  };
  const passive = { passive: true };
  scroller.addEventListener('wheel', onGesture, passive);
  scroller.addEventListener('touchstart', onGesture, passive);
  scroller.addEventListener('touchmove', onGesture, passive);
  scroller.addEventListener('pointerdown', onPointerDown);
  scroller.addEventListener('keydown', onKeyDown);
  return () => {
    scroller.removeEventListener('wheel', onGesture);
    scroller.removeEventListener('touchstart', onGesture);
    scroller.removeEventListener('touchmove', onGesture);
    scroller.removeEventListener('pointerdown', onPointerDown);
    scroller.removeEventListener('keydown', onKeyDown);
  };
}
