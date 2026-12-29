import {
  UI_DURATION_SMOOTH_MS,
  UI_DURATION_SNAPPY_MS,
  UI_SPRING_SMOOTH,
  UI_SPRING_SNAPPY,
} from '@/lib/motion';

// The one way a script slides something into its place, or out of it. All are for an element that
// may move (`motionAllowed`). The caller knows what is moving and what ends it: the reader's
// scrolling, another change, a new size.

/** Where a slide starts, off the element's own place. It ends in that place. */
interface SlideFrom {
  /** How far to the right, in px. */
  x?: number;
  /** How far below, in px. */
  y?: number;
  /** How tall, as a share of its own height. */
  scaleY?: number;
}

interface SlideOptions {
  /** `short` is the time of `snappy` on the curve of `smooth`. */
  pace?: 'smooth' | 'snappy' | 'short';
  /** For one that sets off after another. Until then it is held where it starts. */
  delay?: number;
}

export function playSlide(
  element: Element,
  { x, y, scaleY }: SlideFrom,
  { pace = 'smooth', delay }: SlideOptions = {},
): Animation {
  const start: string[] = [];
  const end: string[] = [];
  const part = (name: string, from: string, to: string) => {
    start.push(`${name}(${from})`);
    end.push(`${name}(${to})`);
  };
  if (x !== undefined) part('translateX', `${x}px`, '0');
  if (y !== undefined) part('translateY', `${y}px`, '0');
  if (scaleY !== undefined) part('scaleY', `${scaleY}`, '1');
  const frames = [{ transform: start.join(' ') }, { transform: end.join(' ') }];
  const fill = delay === undefined ? 'none' : 'backwards';
  if (pace === 'snappy') {
    return element.animate(frames, {
      duration: UI_DURATION_SNAPPY_MS,
      easing: UI_SPRING_SNAPPY,
      delay,
      fill,
    });
  }
  return element.animate(frames, {
    duration: pace === 'short' ? UI_DURATION_SNAPPY_MS : UI_DURATION_SMOOTH_MS,
    easing: UI_SPRING_SMOOTH,
    delay,
    fill,
  });
}

/**
 * Slides `element` from `x` px to the right of its place by the `translate` property, which adds to
 * its `transform`: what is in it, or the element itself, can slide by `playSlide` at the same time.
 */
export function playSlideAcross(element: Element, x: number): Animation {
  return element.animate([{ translate: `${x}px` }, { translate: '0px' }], {
    duration: UI_DURATION_SMOOTH_MS,
    easing: UI_SPRING_SMOOTH,
  });
}

/** Slides `element` from the transform it stands at out to `to`, where it stays. */
export function playSlideOut(element: Element, from: string, to: string): Animation {
  return element.animate([{ transform: from }, { transform: to }], {
    duration: UI_DURATION_SMOOTH_MS,
    easing: UI_SPRING_SMOOTH,
    fill: 'forwards',
  });
}
