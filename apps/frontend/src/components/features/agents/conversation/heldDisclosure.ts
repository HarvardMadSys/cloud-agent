// A disclosure the reader opens or closes in the transcript stays where it is on
// screen while what it shows or hides changes the page below it.
//
// Following the end, the transcript would otherwise keep its end in place: an
// opened Show tool calls grew the page upward, carried the toggle out of view
// with what it opened, and the click seemed to do nothing. Holding a reading
// position, it keeps the row at the reading line, which moves a toggle above
// that line the same way. `useConversationScroll` makes the write; this module
// finds the toggle and says where the write has to put the page.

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
  const offset = toggle.getBoundingClientRect().top - container.getBoundingClientRect().top;
  return { element: toggle, offset, generation, until: performance.now() + HOLD_MS };
}

/**
 * The scroll offset that puts a held toggle back where it was, or null when
 * nothing is held any more: the hold ran out, a later intent (a gesture, a
 * jump, Back to bottom) ended it, or the toggle left the page.
 */
export function heldScrollTop(
  held: HeldDisclosure | null,
  container: Element,
  generation: number,
  maxScroll: number,
): number | null {
  if (held === null || held.generation !== generation || !held.element.isConnected) return null;
  if (performance.now() > held.until) return null;
  const moved =
    held.element.getBoundingClientRect().top - container.getBoundingClientRect().top - held.offset;
  return clampScrollTop(container.scrollTop + moved, maxScroll);
}
