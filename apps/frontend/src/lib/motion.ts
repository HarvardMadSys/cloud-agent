/**
 * The motion tokens, for code that animates with the Web Animations API. A
 * script's animation cannot read a CSS variable, so each value here repeats
 * its namesake in globals.css, and `styles/motionTokens.test.ts` keeps the
 * two equal.
 *
 * A hover or a press takes `fast`, something arriving takes `enter`, and
 * something leaving takes `exit`, about 30% shorter than `enter`. All of them
 * use the one easing.
 */

/** `--ui-duration-fast`: hover and press. */
export const UI_DURATION_FAST_MS = 160;
/** `--ui-duration-enter`: something arriving. */
export const UI_DURATION_ENTER_MS = 240;
/** `--ui-duration-exit`: something leaving. */
export const UI_DURATION_EXIT_MS = 170;
/** `--ui-ease`. */
export const UI_EASE = 'cubic-bezier(0.22, 1, 0.36, 1)';

/**
 * Whether `element` should move: the reader has not asked for reduced motion,
 * and the browser runs Web Animations. The stylesheet's reduced-motion rule
 * cannot switch off a script's animation, so it is asked here.
 */
export function motionAllowed(element: Element): boolean {
  if (typeof element.animate !== 'function') return false;
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  try {
    return !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    // A media query that cannot answer is no reason to make the UI jump.
    return false;
  }
}
