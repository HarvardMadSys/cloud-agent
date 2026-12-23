// A disclosure the reader toggles stays where it is on screen while the page below it changes.
// Following the end would otherwise carry the toggle out of view with what it opened, and holding
// the reading line would move a toggle above that line. `useConversationScroll` makes the write;
// this module says where.

import { glideAround, glideShift } from '@/lib/glide';
import { clampScrollTop } from './readingPosition';

/**
 * How long after the press a layout change is the disclosure's own: long enough for what it opened
 * to finish laying out.
 */
const HOLD_MS = 500;

export interface HeldDisclosure {
  /** What the reader pressed. */
  toggle: Element;
  /** What stays where it is: the toggle, or the start of what it opens above itself. */
  element: Element;
  /** The element's top less the scroller's top, in CSS pixels. */
  offset: number;
  /** The scroll hook's intent generation at the press; a later intent ends the hold. */
  generation: number;
  /** `performance.now()` after which the hold has ended. */
  until: number;
  /** The id the toggle named in `aria-controls` at the press, if any. */
  controls: string | null;
  /** The height of what the toggle opens or closes, at the press (`regionOf`). */
  height: number;
}

/**
 * A button that says whether it is expanded, or a `<details>` summary. A button with a popup opens
 * a menu over the page, which moves nothing.
 */
const DISCLOSURE_SELECTOR = '[aria-expanded]:not([aria-haspopup]), summary';

/** Marks a toggle that stands after what it opens. */
const OPENS_ABOVE = 'data-opens-above';

/**
 * The toggle a press on `target` toggles inside a turn, or null. The composer is not held: it does
 * not move with the page.
 */
export function holdDisclosure(
  target: EventTarget | null,
  container: Element,
  generation: number,
): HeldDisclosure | null {
  if (!(target instanceof Element)) return null;
  const toggle = target.closest(DISCLOSURE_SELECTOR);
  if (toggle === null || !container.contains(toggle)) return null;
  if (toggle.closest('[data-turn-key]') === null) return null;
  const controls = toggle.getAttribute('aria-controls');
  const region = regionOf(toggle, controls);
  const element = opensAbove(toggle) && region ? region : toggle;
  const offset =
    element.getBoundingClientRect().top -
    glideShift(element) -
    container.getBoundingClientRect().top;
  return {
    toggle,
    element,
    offset,
    generation,
    until: performance.now() + HOLD_MS,
    controls,
    height: heightOf(region),
  };
}

/**
 * The last line of a list, about to open the rest of it. The first of those rows takes its place,
 * and it goes to the end. Its region is there while closed, empty, just above it.
 */
function opensAbove(toggle: Element): boolean {
  return toggle.hasAttribute(OPENS_ABOVE) && toggle.getAttribute('aria-expanded') === 'false';
}

/**
 * What a toggle opens or closes: what its `aria-controls` names, a summary's `<details>`, or else
 * the block or turn it sits in.
 */
function regionOf(toggle: Element, controls: string | null): Element | null {
  if (controls !== null) return toggle.ownerDocument.getElementById(controls);
  if (toggle.tagName === 'SUMMARY') return toggle.parentElement;
  return toggle.closest('[data-block-key]') ?? toggle.closest('[data-turn-key]');
}

/**
 * Moves what a pressed toggle displaces: the rows around it slide to where
 * they now are, and what it closes fades out where it was. Called at the
 * press, before the toggle's own handler changes the page.
 */
export function glideDisclosure(toggle: Element): void {
  const region = regionOf(toggle, toggle.getAttribute('aria-controls'));
  const around = region ?? toggle.closest('[data-block-key]') ?? toggle.closest('[data-turn-key]');
  if (!(around instanceof HTMLElement)) return;
  const closing = [...around.children].filter((child) => !child.contains(toggle));
  glideAround(around, { closing });
}

function heightOf(region: Element | null): number {
  return region === null ? 0 : region.getBoundingClientRect().height;
}

/** How much taller that is than at the press; below 0 once closed. */
export function openedHeight(held: HeldDisclosure): number {
  const controls = held.toggle.getAttribute('aria-controls') ?? held.controls;
  const now = heightOf(regionOf(held.toggle, controls));
  // A toggle that names what it controls only while open had none of it at the press.
  return now - (controls === held.controls ? held.height : 0);
}

/** Whether a press still holds its toggle in place. */
export function holdsDisclosure(
  held: HeldDisclosure | null,
  generation: number,
): held is HeldDisclosure {
  if (held === null || held.generation !== generation || !held.element.isConnected) return false;
  return performance.now() <= held.until;
}

/**
 * The scroll offset that puts a held toggle back, or null when the hold is over. Null too while
 * the transcript follows the end and that would leave the toggle on screen, counting only what the
 * toggle opened and not output streamed elsewhere.
 */
export function heldScrollTop(
  held: HeldDisclosure | null,
  container: Element,
  {
    generation,
    maxScroll,
    following,
  }: { generation: number; maxScroll: number; following: boolean },
): number | null {
  if (!holdsDisclosure(held, generation)) return null;
  if (following && held.offset - openedHeight(held) >= 0) return null;
  const moved =
    held.element.getBoundingClientRect().top -
    glideShift(held.element) -
    container.getBoundingClientRect().top -
    held.offset;
  return clampScrollTop(container.scrollTop + moved, maxScroll);
}
