/**
 * The motion tokens, for code that animates with the Web Animations API. A
 * script's animation cannot read a CSS variable, so each value here repeats
 * its namesake in globals.css, and `styles/motionTokens.test.ts` keeps the
 * two equal.
 *
 * A hover or a press takes `fast`, something arriving takes `enter`, and
 * something leaving takes `exit`, about 30% shorter than `enter`, on the one
 * easing. A transform takes a spring preset instead (below).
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
 * The springs, for a transform. `snappy` is a control answering a press and
 * overshoots slightly; `smooth` is a surface arriving; `gentle` is the same
 * curve over a longer time, for an agent's state and what a live run adds.
 * Colour and opacity keep `UI_EASE`.
 */
export const UI_DURATION_SNAPPY_MS = 260;
export const UI_DURATION_SMOOTH_MS = 360;
export const UI_DURATION_GENTLE_MS = 560;
export const UI_SPRING_SNAPPY =
  'linear(0, 0.101, 0.31, 0.535, 0.726, 0.867, 0.959, 1.011, 1.033, 1.038, 1.034, 1.026, 1.017, 1.01, 1.005, 1.001, 0.999, 0.999, 1)';
export const UI_SPRING_SMOOTH =
  'linear(0, 0.1, 0.287, 0.473, 0.627, 0.743, 0.827, 0.886, 0.925, 0.952, 0.969, 0.98, 0.987, 0.992, 0.995, 0.997, 1)';
export const UI_SPRING_GENTLE = UI_SPRING_SMOOTH;

/** `--ui-shift-sm`: how far a row, a label or an opened section settles as it arrives. */
export const UI_SHIFT_SM_PX = 4;
/** `--ui-shift-lg`: how far a side panel travels from the edge it is on. */
export const UI_SHIFT_LG_PX = 24;
/** `--ui-stagger`: between the parts of a group that arrives together. */
export const UI_STAGGER_MS = 30;
/** At most this many parts are staggered; the rest arrive with the last of them. */
export const UI_STAGGER_MOST = 4;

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

/**
 * Whether `element` may fade: the browser runs Web Animations. With reduced
 * motion a surface or a label still fades, over `UI_DURATION_FAST_MS` and
 * without moving; only `motionAllowed` permits movement.
 */
export function fadeAllowed(element: Element): boolean {
  return typeof element.animate === 'function';
}
