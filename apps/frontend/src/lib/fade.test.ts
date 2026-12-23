// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { playExit, playFadeIn } from './fade';
import { UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_DURATION_FAST_MS, UI_EASE } from './motion';

const animate = vi.fn((_frames: Keyframe[], _timing: KeyframeAnimationOptions) => ({}));
const element = document.createElement('p');
let reduced = false;

beforeEach(() => {
  reduced = false;
  animate.mockClear();
  element.animate = animate as unknown as Element['animate'];
  vi.stubGlobal('matchMedia', () => ({ matches: reduced }));
});
afterEach(() => vi.unstubAllGlobals());

const durations = () => animate.mock.calls.map(([, timing]) => timing.duration);
const delays = () => animate.mock.calls.map(([, timing]) => timing.delay);

describe('playFadeIn', () => {
  it('goes from where it is to full, or to the opacity the element has at rest', () => {
    playFadeIn(element);
    playFadeIn(element, { from: 0.4 });
    playFadeIn(element, { toOwn: true });
    expect(animate.mock.calls.map(([frames]) => frames)).toEqual([
      [{ opacity: 0 }, { opacity: 1 }],
      [{ opacity: 0.4 }, { opacity: 1 }],
      [{ opacity: 0, offset: 0 }],
    ]);
  });

  it('is short and waits for nothing with reduced motion', () => {
    playFadeIn(element, { delay: 30 });
    playFadeIn(element, { delay: 30, quick: true });
    reduced = true;
    playFadeIn(element, { delay: 30 });
    expect(durations()).toEqual([UI_DURATION_ENTER_MS, UI_DURATION_FAST_MS, UI_DURATION_FAST_MS]);
    expect(delays()).toEqual([30, 30, 0]);
  });
});

describe('playExit', () => {
  it('fades out unless told otherwise, is held at its end, and is short with reduced motion', () => {
    playExit(element, { opacity: 0.5 });
    playExit(element, { opacity: 1 }, { opacity: 0 }, true);
    reduced = true;
    playExit(element, { opacity: 1 });
    expect(animate.mock.calls[0]).toEqual([
      [{ opacity: 0.5 }, { opacity: 0 }],
      { duration: UI_DURATION_EXIT_MS, easing: UI_EASE, fill: 'forwards' },
    ]);
    expect(durations().slice(1)).toEqual([UI_DURATION_FAST_MS, UI_DURATION_FAST_MS]);
  });
});
