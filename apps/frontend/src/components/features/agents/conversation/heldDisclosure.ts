// A disclosure the reader opens or closes in the transcript stays where it is on
// screen while what it shows or hides changes the page below it.
//
// Following the end, the transcript would otherwise keep its end in place: an
// opened Show tool calls grew the page upward, carried the toggle out of view
// with what it opened, and the click seemed to do nothing. It still follows
// when what opened is short enough to leave the toggle on screen, so output
// streaming in meanwhile does not stop it following. Holding a reading
// position, it keeps the row at the reading line, which moves a toggle above
// that line the same way. `useConversationScroll` makes the write; this module
// finds the toggle and says where the write has to put the page.

import { glideAround, glideShift } from '@/lib/glide';
import { clampScrollTop } from './readingPosition';

/**
 * How long after the press a layout change is the disclosure's own. Long
 * enough for what it opened to finish laying out; after it, the transcript
 * holds the reading position as it does for any other change.
 */
const HOLD_MS = 500;

/** A toggle the reader pressed, and where it was when they pressed it. */
export interface HeldDisclosure {
  element: Element;
  /** The toggle's top less the scroller's top, in CSS pixels. */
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
 * What toggles a disclosure in the transcript: a button that says whether it
 * is expanded, or a `<details>` summary. A button with a popup opens a menu
 * over the page, which moves nothing.
 */
const DISCLOSURE_SELECTOR = '[aria-expanded]:not([aria-haspopup]), summary';

/**
 * The disclosure toggle a press on `target` toggles in one of the transcript's
 * turns, held where it is now, or null when the press toggles none. The
 * composer and other controls outside a turn are not held: the sticky composer
 * does not move with the page.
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
  const offset =
    toggle.getBoundingClientRect().top - glideShift(toggle) - container.getBoundingClientRect().top;
  const controls = toggle.getAttribute('aria-controls');
  return {
    element: toggle,
    offset,
    generation,
    until: performance.now() + HOLD_MS,
    controls,
    height: heightOf(regionOf(toggle, controls)),
  };
}

/**
 * What a toggle opens or closes: the element its `aria-controls` names, the
 * `<details>` of a summary, or else the block, or failing that the turn, that
 * it sits in.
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

/** How much taller what the toggle opens or closes is than at the press; below 0 once closed. */
export function openedHeight(held: HeldDisclosure): number {
  const controls = held.element.getAttribute('aria-controls') ?? held.controls;
  const now = heightOf(regionOf(held.element, controls));
  // A toggle that names what it controls only while open had none of it at the press.
  return now - (controls === held.controls ? held.height : 0);
}

/**
 * The scroll offset that puts a held toggle back where it was, or null when
 * nothing is held any more: the hold ran out, a later intent (a gesture, a
 * jump, Back to bottom) ended it, or the toggle left the page. Null as well
 * while the transcript follows the end and following would leave the toggle
 * on screen: what it opened is short, or it closed. Only what the toggle
 * opened counts toward that, not output streamed elsewhere in the meantime.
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
  if (held === null || held.generation !== generation || !held.element.isConnected) return null;
  if (performance.now() > held.until) return null;
  if (following && held.offset - openedHeight(held) >= 0) return null;
  const moved =
    held.element.getBoundingClientRect().top -
    glideShift(held.element) -
    container.getBoundingClientRect().top -
    held.offset;
  return clampScrollTop(container.scrollTop + moved, maxScroll);
}
