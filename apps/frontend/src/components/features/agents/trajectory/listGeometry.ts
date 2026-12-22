// Where the step list and its rows are on screen, read from the page.
//
// A row that is gliding to its place (`lib/glide.ts`) is read where it is laid
// out, not where it is drawn on the way there: the list holds its place by its
// rows' tops.

import { glideShift } from '@/lib/glide';

/** The page's scroller, which the list shares with the composer that stays over its end. */
export function scrollerOf(section: HTMLElement): HTMLElement | null {
  for (let node = section.parentElement; node; node = node.parentElement) {
    const { overflowY } = getComputedStyle(node);
    if (overflowY === 'auto' || overflowY === 'scroll') return node;
  }
  return null;
}

export function dockOf(scroller: HTMLElement): HTMLElement | null {
  return scroller.querySelector<HTMLElement>('[data-composer-dock]');
}

/**
 * Where the list's sticky header ends once it sticks: rows are placed relative
 * to it. At the top of the page the header itself is lower, by the padding
 * above it, so its own position would change with the scroll.
 */
export function headerBottom(section: HTMLElement, scroller: HTMLElement): number {
  const header = section.querySelector('[data-trajectory-header]');
  return scroller.getBoundingClientRect().top + (header?.getBoundingClientRect().height ?? 0);
}

/** Where rows show: from the list's sticky header down to the composer. */
export function viewOf(
  section: HTMLElement,
  scroller: HTMLElement,
): { edge: number; foot: number } {
  const dock = dockOf(scroller);
  const foot = dock ? dock.getBoundingClientRect().top : scroller.getBoundingClientRect().bottom;
  return { edge: headerBottom(section, scroller), foot };
}

/** An element's top and bottom where it is laid out. */
export function placeOf(element: Element): { top: number; bottom: number } {
  const { top, bottom } = element.getBoundingClientRect();
  const shift = glideShift(element);
  return { top: top - shift, bottom: bottom - shift };
}
