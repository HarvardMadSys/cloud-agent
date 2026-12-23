import {
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_EASE,
} from '@/lib/motion';

// The one way in and the one way out for what a script fades. Both are for an element that may
// fade (`fadeAllowed`). With reduced motion they take the shorter time and wait for nothing.

interface FadeIn {
  /** Where it starts, if it was partly there already. */
  from?: number;
  /** To whatever opacity it has at rest, for one that may be faint there. */
  toOwn?: boolean;
  /** For what arrives just before it, or slides across it. */
  delay?: number;
  /** In the shorter time for every reader. */
  quick?: boolean;
}

export function playFadeIn(
  element: Element,
  { from = 0, toOwn = false, delay = 0, quick = false }: FadeIn = {},
): Animation {
  const moves = motionAllowed(element);
  const frames = toOwn ? [{ opacity: from, offset: 0 }] : [{ opacity: from }, { opacity: 1 }];
  return element.animate(frames, {
    duration: moves && !quick ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS,
    easing: UI_EASE,
    delay: moves ? delay : 0,
    fill: 'backwards',
  });
}

/** Takes `element` from one state to the other, which it keeps until the caller ends the exit. */
export function playExit(
  element: Element,
  from: Keyframe,
  to: Keyframe = { opacity: 0 },
  quick = false,
): Animation {
  return element.animate([from, to], {
    duration: motionAllowed(element) && !quick ? UI_DURATION_EXIT_MS : UI_DURATION_FAST_MS,
    easing: UI_EASE,
    fill: 'forwards',
  });
}
