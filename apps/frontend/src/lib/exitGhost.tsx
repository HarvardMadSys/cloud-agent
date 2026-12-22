'use client';

import { useLayoutEffect, useRef } from 'react';
import { motionAllowed, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';

/** Marks the copy, so a second exit never copies a copy. */
const GHOST = 'data-exit-ghost';

/** What a copy must not keep: it is a picture, not a second control. */
const IDENTITY = ['id', 'role', 'name', 'for', 'tabindex', 'data-testid', 'data-modal-popup'];

/** A copy larger than this is not worth making for a 170ms fade. */
const MAX_NODES = 1500;

function strip(element: Element) {
  for (const name of IDENTITY) element.removeAttribute(name);
  for (const { name } of [...element.attributes]) {
    if (name.startsWith('aria-')) element.removeAttribute(name);
  }
}

type Scroll = [top: number, left: number];

export interface GhostOptions {
  /**
   * The element's parent, for an element React has already taken out of the
   * page: the copy is drawn there.
   */
  parent?: ParentNode | null;
  /**
   * How far through its entrance the element was, from 0 to 1, for an element
   * already out of the page, whose style can no longer be read.
   */
  arrived?: number;
  /** Where the elements inside were scrolled to, for the same case. */
  scrolled?: Map<Element, Scroll>;
  /** Whether to show the copy, asked once the current update has finished. */
  when?: () => boolean;
}

/** Where `element` stands now: read from the page, or worked out from `arrived`. */
function standing(element: HTMLElement, arrived: number | undefined) {
  if (element.isConnected) {
    const computed = getComputedStyle(element);
    if (computed.display === 'none' || computed.visibility === 'hidden') return null;
    return {
      opacity: computed.opacity,
      transform: computed.transform === 'none' ? 'scale(1)' : computed.transform,
    };
  }
  const progress = Math.max(0, Math.min(1, arrived ?? 1));
  const eased = 1 - (1 - progress) ** 3;
  return { opacity: String(eased), transform: `scale(${0.96 + 0.04 * eased})` };
}

/**
 * Fades a copy of `element` out from where it stands, in its parent. Call it
 * as the element is removed. The copy is shown only once the element has
 * really gone (a development build runs every cleanup once on mount, with
 * nothing removed), or when `when` says so. It starts at the element's
 * current opacity and transform, so an element closed half way through its
 * entrance turns round from there.
 */
export function leaveGhost(element: HTMLElement, options: GhostOptions = {}): void {
  const parent = element.parentNode ?? options.parent;
  if (!parent || element.hasAttribute(GHOST) || element.hidden) return;
  if (!motionAllowed(element)) return;
  const from = standing(element, options.arrived);
  if (!from) return;
  const inside = [...element.querySelectorAll('*')];
  if (inside.length > MAX_NODES) return;

  const scrolled: [number, Scroll][] = [];
  [element, ...inside].forEach((part, index) => {
    const at = options.scrolled?.get(part) ?? [part.scrollTop, part.scrollLeft];
    if (at[0] || at[1]) scrolled.push([index, at]);
  });
  const after = element.nextSibling;
  const ghost = element.cloneNode(true) as HTMLElement;
  ghost.setAttribute(GHOST, '');
  ghost.setAttribute('inert', '');
  strip(ghost);
  const copies = [...ghost.querySelectorAll('*')];
  copies.forEach(strip);
  ghost.setAttribute('aria-hidden', 'true');
  // The copy plays no entrance of its own and takes no press.
  ghost.style.animation = 'none';
  ghost.style.pointerEvents = 'none';
  const when = options.when ?? (() => !element.isConnected);

  queueMicrotask(() => {
    if (!when() || !parent.isConnected) return;
    parent.insertBefore(ghost, after?.parentNode === parent ? after : null);
    for (const [index, [top, left]] of scrolled) {
      const copy = index === 0 ? ghost : copies[index - 1];
      copy.scrollTop = top;
      copy.scrollLeft = left;
    }
    const remove = () => ghost.remove();
    try {
      const animation = ghost.animate(
        [from, { opacity: 0, transform: `${from.transform} scale(0.98)` }],
        { duration: UI_DURATION_EXIT_MS, easing: UI_EASE, fill: 'forwards' },
      );
      animation.finished.then(remove, remove);
    } catch {
      remove();
    }
  });
}

/**
 * Lets the surface it is drawn in leave the page gradually. React removes a
 * closed menu or dialog at once, and everything that relies on that (focus
 * going back to the trigger, the page behind waking up, a test that expects
 * the menu gone) keeps working: the surface itself is removed immediately,
 * and a copy that takes no input fades out in its place for the length of an
 * exit. Only for a surface drawn over the page (fixed or absolute): a copy of
 * something in the flow would hold its room until it had faded.
 *
 * It marks its parent element, so it goes directly inside the surface's root.
 * With reduced motion, or where a browser has no Web Animations, it does
 * nothing.
 */
export function ExitGhost() {
  const mark = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const surface = mark.current?.parentElement;
    // The cleanup of a removed component runs before React takes its
    // elements out of the page, so the surface can still be measured.
    return () => {
      if (surface) leaveGhost(surface);
    };
  }, []);
  return <span ref={mark} hidden />;
}
