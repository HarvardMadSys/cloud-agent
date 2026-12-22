'use client';

import { useLayoutEffect, useRef, type RefObject } from 'react';

/**
 * One rule under a strip of tabs that slides to the current tab, in place of
 * each tab drawing its own, which jumps from one to the next.
 *
 * The strip takes `SLIDING_STRIP` and the returned `strip` ref, and holds one
 * decorative element with `SLIDING_INDICATOR` and the `indicator` ref, plus
 * its colour, its height and a negative top margin that lifts it from the
 * tab's bottom edge to where the tab's own rule is. The strip is the element
 * that scrolls, where one does, so the rule scrolls with the tabs.
 *
 * Each tab keeps its own rule and hides it while the strip has
 * `data-sliding` (`group-data-[sliding]/strip:`). The hook sets that only once
 * it has placed the shared rule, so the tab's own rule is what shows before
 * hydration, where nothing can be measured (a hidden strip, a test's DOM),
 * and in forced colours, whose rules for the current tab are written for the
 * tab's own (`globals.css`).
 *
 * The rule is placed with a transform alone, from the tab's offsets in the
 * strip, which a transform on an ancestor (a page or a panel arriving) does
 * not change. It moves on the snappy spring when another tab becomes current,
 * and a press on a third tab meanwhile turns it from where it is. Its first
 * placement, and one that follows a resize, a font arriving or a tab added
 * before it, are made at once: there the rule stays with its tab.
 */
export const SLIDING_STRIP = 'group/strip relative';

export const SLIDING_INDICATOR =
  'pointer-events-none invisible absolute left-0 top-0 w-px origin-left data-[placed]:visible data-[animate]:transition-transform data-[animate]:duration-snappy data-[animate]:ease-spring-snappy';

/** The current tab of a strip, as a link or a tab marks it. */
const CURRENT = '[aria-current="page"], [aria-selected="true"], [aria-pressed="true"]';

/** Where `tab` is in `strip`, from its padding edge, or null if it is not laid out in it. */
function placeIn(strip: HTMLElement, tab: HTMLElement) {
  const width = tab.offsetWidth;
  if (!width) return null;
  let x = 0;
  let y = tab.offsetHeight;
  let node: HTMLElement | null = tab;
  while (node && node !== strip) {
    x += node.offsetLeft;
    y += node.offsetTop;
    node = node.offsetParent as HTMLElement | null;
  }
  return node === strip ? { x, y, width } : null;
}

function forcedColors(): boolean {
  try {
    return window.matchMedia?.('(forced-colors: active)').matches ?? false;
  } catch {
    return false;
  }
}

/**
 * Keeps the strip's shared rule under its current tab. `current` names that
 * tab (any value that changes when another becomes current), and `layout` is
 * whatever else moves the tabs when it changes, such as their number.
 */
export function useSlidingIndicator<S extends HTMLElement = HTMLElement>(
  current: unknown,
  layout?: unknown,
): { strip: RefObject<S>; indicator: RefObject<HTMLSpanElement> } {
  const strip = useRef<S>(null);
  const indicator = useRef<HTMLSpanElement>(null);
  // The tab the rule was last placed under, to tell a change of tab, which
  // slides, from the same tab having moved, which does not.
  const placedUnder = useRef<{ current: unknown } | null>(null);

  useLayoutEffect(() => {
    const stripEl = strip.current;
    const rule = indicator.current;
    if (!stripEl || !rule) return;

    const place = () => {
      const tab = stripEl.querySelector<HTMLElement>(CURRENT);
      const at = tab && !forcedColors() ? placeIn(stripEl, tab) : null;
      if (!at) {
        delete stripEl.dataset.sliding;
        delete rule.dataset.placed;
        delete rule.dataset.animate;
        rule.style.transform = '';
        placedUnder.current = null;
        return;
      }
      const transform = `translate(${at.x}px, ${at.y}px) scaleX(${at.width})`;
      const moved = placedUnder.current !== null && placedUnder.current.current !== current;
      placedUnder.current = { current };
      if (rule.style.transform === transform && rule.dataset.placed !== undefined) return;
      // The transition is the one in force when the transform changes, so
      // naming it first slides the rule, and withdrawing it first places it.
      if (moved) rule.dataset.animate = '';
      else delete rule.dataset.animate;
      rule.style.transform = transform;
      rule.dataset.placed = '';
      stripEl.dataset.sliding = '';
    };

    place();
    if (typeof ResizeObserver === 'undefined') return;
    // The strip, and every tab in it: a tab before the current one that
    // changes its width moves the current one without resizing it.
    const observer = new ResizeObserver(place);
    observer.observe(stripEl);
    for (const child of stripEl.children) if (child !== rule) observer.observe(child);
    return () => observer.disconnect();
  }, [current, layout]);

  return { strip, indicator };
}
