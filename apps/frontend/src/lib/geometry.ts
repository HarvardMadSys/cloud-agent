// Where an element is on the page, and what of it a movement has to look out for. Used by
// everything that measures or moves one: glides, exits, the sliding rule of a tab strip.

/** The element whose scrolling moves `element`, or null when only the page does. */
export function scrollerOf(element: Element): HTMLElement | null {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const { overflowY } = getComputedStyle(node);
    if (overflowY === 'auto' || overflowY === 'scroll') return node;
  }
  return null;
}

/** How much of what `element` holds is scrolled out of view, in it or in a list inside it. */
export function hiddenHeight(element: HTMLElement): number {
  let hidden = element.scrollHeight - element.clientHeight;
  for (const part of Array.from(element.querySelectorAll('*'))) {
    const more = part.scrollHeight - part.clientHeight;
    if (more <= hidden) continue;
    const { overflowY } = getComputedStyle(part);
    if (overflowY === 'auto' || overflowY === 'scroll') hidden = more;
  }
  return Math.max(0, hidden);
}

export interface PlaceIn {
  top: number;
  left: number;
  width: number;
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

/** How far its own transform draws `element` from its place, leaving out what holds it. */
export function translationOf(element: Element): { x: number; y: number } {
  const { transform } = getComputedStyle(element);
  if (!transform || transform === 'none') return { x: 0, y: 0 };
  const { e, f } = new DOMMatrixReadOnly(transform);
  return { x: e, y: f };
}

/**
 * Whether a menu opened from inside `element` is on screen. It is placed against the window, and a
 * transform on something that holds it would take the window's place.
 */
export function menuOpenIn(element: Element): boolean {
  return element.querySelector('[aria-haspopup][aria-expanded="true"]') !== null;
}
