'use client';

import { useLayoutEffect, useRef } from 'react';
import { playExit } from '@/lib/fade';
import { translationOf } from '@/lib/geometry';
import { motionAllowed } from '@/lib/motion';
import { playSlideOut } from '@/lib/slide';
import { raise } from '@/lib/topLayer';

/** Marks the copy, so a second exit never copies a copy. */
const GHOST = 'data-exit-ghost';

/** What a copy must not keep: it is a picture, not a second control. */
const IDENTITY = [
  'id',
  'role',
  'name',
  'for',
  'tabindex',
  'data-testid',
  'data-modal-popup',
  // What names a row of the transcript or the step list to the code that finds
  // and places rows.
  'data-block-key',
  'data-list-row',
  'data-turn-key',
  'data-step-key',
  'data-section-key',
  'data-call-group',
  'data-turn-job',
  'data-run-outcome',
  // What names a control to a page that gives it focus once a change is drawn.
  'data-focus',
];

/** A copy larger than this is not worth making for a 170ms fade. */
export const MAX_COPY_NODES = 1500;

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

/**
 * On an element whose children are the marks of a chart, each placed by itself.
 * A long run has thousands in the width of a page, most of them under others,
 * so a copy that fades has some of them only, evenly taken.
 */
const MARKS = '[data-marks]';
const MOST_MARKS = 400;

function marksIn(element: Element): number {
  return [element, ...element.querySelectorAll(MARKS)]
    .filter((node) => node.matches(MARKS))
    .reduce((sum, node) => sum + node.childElementCount, 0);
}

/** How many elements a copy of `element` has. */
export function copySize(element: Element): number {
  const marks = marksIn(element);
  return element.querySelectorAll('*').length - marks + Math.min(marks, MOST_MARKS);
}

/** Clones `node` with one in `every` of its marks. */
function cloneOf(node: Node, every: number): Node {
  if (every <= 1 || !(node instanceof Element)) return node.cloneNode(true);
  const copy = node.cloneNode(false);
  const thinned = node.matches(MARKS);
  node.childNodes.forEach((child, at) => {
    if (!thinned || at % every === 0) copy.appendChild(cloneOf(child, every));
  });
  return copy;
}

/**
 * A copy of `element` to draw while it leaves: it takes no input, has no
 * role, name or id, and is not read out. A copy is never made of a copy.
 */
export function inertCopy(element: HTMLElement): HTMLElement {
  // An odd step, or a chart whose lanes take turns would lose one of them.
  const every = Math.ceil(marksIn(element) / MOST_MARKS) | 1;
  const ghost = cloneOf(element, every) as HTMLElement;
  ghost.setAttribute(GHOST, '');
  ghost.setAttribute('inert', '');
  strip(ghost);
  ghost.querySelectorAll('*').forEach(strip);
  ghost.setAttribute('aria-hidden', 'true');
  // The copy plays no entrance of its own, nor does anything in it: a scrim
  // or a panel inside would otherwise fade in again as the copy fades out.
  ghost.style.animation = 'none';
  for (const copy of ghost.querySelectorAll<HTMLElement>('[class*="ui-"]')) {
    copy.style.animation = 'none';
  }
  ghost.style.pointerEvents = 'none';
  return ghost;
}

/** Whether `element` is such a copy. */
export function isInertCopy(element: Element): boolean {
  return element.hasAttribute(GHOST);
}

/** Whether `element` is such a copy, or is in one. */
export function inInertCopy(element: Element): boolean {
  return element.closest(`[${GHOST}]`) !== null;
}

/** Puts `copy` out of the flow at `place`, in px, whatever margins and limits it has. */
export function placeCopy(
  copy: HTMLElement,
  position: 'absolute' | 'fixed',
  place: Partial<Record<'top' | 'left' | 'right' | 'width' | 'height', number>>,
) {
  Object.assign(copy.style, { position, maxWidth: 'none', margin: '0' });
  for (const [side, px] of Object.entries(place)) copy.style.setProperty(side, `${px}px`);
}

/**
 * Call once `element`, placed at `top` and `left` of the window, is in the page. Something above it
 * with a transform or containment is what it is placed against instead, and this makes up for that.
 */
export function correctPlace(element: HTMLElement, { top, left }: { top: number; left: number }) {
  const at = element.getBoundingClientRect();
  const { x, y } = translationOf(element);
  const down = top - (at.top - y);
  const right = left - (at.left - x);
  // Less than that is the rounding of the layout.
  if (Math.abs(down) < 0.05 && Math.abs(right) < 0.05) return;
  const { style } = element;
  style.setProperty('top', `${top + down}px`, style.getPropertyPriority('top'));
  style.setProperty('left', `${left + right}px`, style.getPropertyPriority('left'));
}

/** `playExit` for a copy, which goes from the page as it ends. */
export function exitCopy(
  copy: HTMLElement,
  from: Keyframe,
  to?: Keyframe,
  quick?: boolean,
): Animation {
  const animation = playExit(copy, from, to, quick);
  const remove = () => copy.remove();
  animation.finished.then(remove, remove);
  return animation;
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

/** Where a sheet at the window's foot leaves to; `''` for any other surface (`motion.css`). */
const footOf = (panel: HTMLElement | null) =>
  panel?.matches('.ui-sheet-panel')
    ? getComputedStyle(panel).getPropertyValue('--ui-away').trim()
    : '';

/** Takes a sheet's copy back under the window's foot, from where it was, while its scrim fades. */
function sink(ghost: HTMLElement, panel: HTMLElement, from: string, to: string) {
  const scrim = ghost.querySelector('.ui-scrim');
  if (scrim) playExit(scrim, { opacity: 1 });
  const remove = () => ghost.remove();
  playSlideOut(panel, from, to).finished.then(remove, remove);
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
  if (inside.length > MAX_COPY_NODES) return;

  const scrolled: [number, Scroll][] = [];
  [element, ...inside].forEach((part, index) => {
    const at = options.scrolled?.get(part) ?? [part.scrollTop, part.scrollLeft];
    if (at[0] || at[1]) scrolled.push([index, at]);
  });
  const after = element.nextSibling;
  const ghost = inertCopy(element);
  const copies = [...ghost.querySelectorAll('*')];
  // A dialog's root covers the window, and its scrim with it. Shrinking that
  // would draw the scrim's edges inside the window's, so the root only fades
  // and the panel in it is what gives way.
  const panel = ghost.querySelector<HTMLElement>('.ui-dialog-panel');
  const shown = element.isConnected ? element.querySelector('.ui-dialog-panel') : null;
  const stood = shown ? getComputedStyle(shown).transform : 'none';
  const when = options.when ?? (() => !element.isConnected);

  queueMicrotask(() => {
    if (!when() || !parent.isConnected) return;
    parent.insertBefore(ghost, after?.parentNode === parent ? after : null);
    if (ghost.hasAttribute('popover')) raise(ghost);
    for (const [index, [top, left]] of scrolled) {
      const copy = index === 0 ? ghost : copies[index - 1];
      copy.scrollTop = top;
      copy.scrollLeft = left;
    }
    try {
      const foot = footOf(panel);
      if (panel && foot) {
        sink(ghost, panel, stood, foot);
        return;
      }
      const leaving = panel ? from.transform : `${from.transform} scale(0.98)`;
      exitCopy(ghost, from, { opacity: 0, transform: leaving });
      // A drawer goes back over the edge it came from.
      const away = panel?.matches('.ui-drawer-panel') ? 'translateX(24px)' : 'scale(0.98)';
      if (panel) playExit(panel, { transform: 'scale(1)' }, { transform: away });
    } catch {
      ghost.remove();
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
