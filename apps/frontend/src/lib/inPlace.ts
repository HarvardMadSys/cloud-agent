'use client';

import { exitCopy, inertCopy, placeCopy } from '@/lib/exitGhost';
import { playExit, playFadeIn } from '@/lib/fade';
import type { PlaceIn } from '@/lib/geometry';
import { fadeAllowed, motionAllowed, UI_DURATION_SMOOTH_MS, UI_SPRING_SMOOTH } from '@/lib/motion';

/**
 * Something in the flow of a page that opens and closes: the rows of a project
 * in the task list, the search panel over it. What opens fades in and settles
 * into place (`arriveInPlace`). What closes is gone from the page at once, and
 * a copy that takes no input fades out where it was (`leaveAsCopy`), out of
 * the flow, so what is below it can close the gap meanwhile.
 *
 * Opened again before the copy has gone, it starts from what is drawn of the
 * copy, and closed again while it arrives, the copy starts from there: `key`
 * says that the two are the same thing. The copy is drawn in `host`, which has
 * to be positioned.
 *
 * With reduced motion both fade and nothing moves.
 */

/** A copy of more than this is not worth making for the length of an exit. */
const MOST_NODES = 3000;

/** How opaque something is drawn, and how far below its place. */
interface Drawn {
  opacity: number;
  y: number;
}

interface Playing {
  from: Drawn;
  to: Drawn;
  fade: Animation;
  move: Animation | null;
}

const AT_REST: Drawn = { opacity: 1, y: 0 };
const playing = new WeakMap<Element, Playing>();

function between(from: number, to: number, animation: Animation | null): number {
  // An element taken out of the page has no computed style, and its
  // animations still know how far they were.
  const progress = animation?.effect?.getComputedTiming().progress ?? 1;
  return from + (to - from) * progress;
}

function drawn(element: Element): Drawn {
  const play = playing.get(element);
  if (!play) return AT_REST;
  const { from, to, fade, move } = play;
  return { opacity: between(from.opacity, to.opacity, fade), y: between(from.y, to.y, move) };
}

function leavingCopy(host: Element, key: string): HTMLElement | undefined {
  return [...host.children].find(
    (child): child is HTMLElement => child instanceof HTMLElement && child.dataset.leaving === key,
  );
}

const shifted = (y: number) => ({ transform: `translateY(${y}px)` });

function settle(element: HTMLElement, from: number): Animation {
  return element.animate([shifted(from), shifted(0)], {
    duration: UI_DURATION_SMOOTH_MS,
    easing: UI_SPRING_SMOOTH,
  });
}

/** `element` has just opened: it fades in, from `shift` px below its place (negative: above). */
export function arriveInPlace(element: HTMLElement, host: Element, key: string, shift: number) {
  if (!fadeAllowed(element)) return;
  const copy = leavingCopy(host, key);
  const from = copy ? drawn(copy) : { opacity: 0, y: shift };
  copy?.remove();
  const fade = playFadeIn(element, { from: from.opacity });
  const move = motionAllowed(element) && from.y !== 0 ? settle(element, from.y) : null;
  playing.set(element, { from, to: AT_REST, fade, move });
}

/**
 * Draws a copy of `element` leaving `host`, where it stood at `place`, moving
 * `shift` px down (negative: up) as it goes. `element` may already be out of
 * the page.
 */
export function leaveAsCopy(
  element: HTMLElement,
  host: Element,
  key: string,
  { place, shift = 0 }: { place: PlaceIn; shift?: number },
): HTMLElement | null {
  if (!fadeAllowed(host) || element.querySelectorAll('*').length > MOST_NODES) return null;
  const from = drawn(element);
  const to = { opacity: 0, y: motionAllowed(host) ? shift : from.y };
  leavingCopy(host, key)?.remove();
  const copy = inertCopy(element);
  copy.dataset.leaving = key;
  const { top, left, width } = place;
  placeCopy(copy, 'absolute', { top, left, width });
  host.append(copy);
  const fade = exitCopy(copy, { opacity: from.opacity });
  const still = from.y === 0 && to.y === 0;
  const move = still ? null : playExit(copy, shifted(from.y), shifted(to.y));
  playing.set(copy, { from, to, fade, move });
  return copy;
}
