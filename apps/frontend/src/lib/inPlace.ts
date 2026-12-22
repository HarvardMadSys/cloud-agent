'use client';

import { inertCopy } from '@/lib/exitGhost';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_DURATION_SMOOTH_MS,
  UI_EASE,
  UI_SPRING_SMOOTH,
} from '@/lib/motion';

/**
 * Something in the flow of a page that opens and closes: the rows of a project
 * in the task list, the search panel over it. What opens fades in and settles
 * into place (`arriveInPlace`). What closes is gone from the page at once, and
 * a copy that takes no input fades out where it was (`leaveInPlace`), out of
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

export interface PlaceIn {
  top: number;
  left: number;
  width: number;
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
  const moves = motionAllowed(element);
  const fade = element.animate([{ opacity: from.opacity }, { opacity: 1 }], {
    duration: moves ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS,
    easing: UI_EASE,
  });
  const move = moves && from.y !== 0 ? settle(element, from.y) : null;
  playing.set(element, { from, to: AT_REST, fade, move });
}

/**
 * Draws a copy of `element` leaving `host`, where it stood at `place`, moving
 * `shift` px down (negative: up) as it goes. `element` may already be out of
 * the page.
 */
export function leaveInPlace(
  element: HTMLElement,
  host: Element,
  key: string,
  { place, shift = 0 }: { place: PlaceIn; shift?: number },
): HTMLElement | null {
  if (!fadeAllowed(host) || element.querySelectorAll('*').length > MOST_NODES) return null;
  const from = drawn(element);
  const moves = motionAllowed(host);
  const to = { opacity: 0, y: moves ? shift : from.y };
  leavingCopy(host, key)?.remove();
  const copy = inertCopy(element);
  copy.dataset.leaving = key;
  Object.assign(copy.style, {
    position: 'absolute',
    top: `${place.top}px`,
    left: `${place.left}px`,
    width: `${place.width}px`,
    margin: '0',
  });
  host.append(copy);
  const duration = moves ? UI_DURATION_EXIT_MS : UI_DURATION_FAST_MS;
  const fade = copy.animate([{ opacity: from.opacity }, { opacity: 0 }], {
    duration,
    easing: UI_EASE,
    fill: 'forwards',
  });
  let move: Animation | null = null;
  if (from.y !== 0 || to.y !== 0) {
    move = copy.animate([shifted(from.y), shifted(to.y)], {
      duration,
      easing: UI_EASE,
      fill: 'forwards',
    });
  }
  playing.set(copy, { from, to, fade, move });
  const remove = () => copy.remove();
  fade.finished.then(remove, remove);
  return copy;
}

/**
 * `element`'s place in `host`, from the layout, which a transform does not
 * disturb; null if it has none there.
 */
export function placeIn(host: HTMLElement, element: HTMLElement): PlaceIn | null {
  let top = 0;
  let left = 0;
  let node: HTMLElement | null = element;
  while (node && node !== host) {
    top += node.offsetTop;
    left += node.offsetLeft;
    node = node.offsetParent as HTMLElement | null;
  }
  return node === host ? { top, left, width: element.offsetWidth } : null;
}
