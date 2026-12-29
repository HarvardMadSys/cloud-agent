// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  UI_DURATION_SMOOTH_MS,
  UI_DURATION_SNAPPY_MS,
  UI_SPRING_SMOOTH,
  UI_SPRING_SNAPPY,
} from '@/lib/motion';
import { playSlide, playSlideAcross } from './slide';

const animate = vi.fn();
const element = document.createElement('div');
element.animate = animate;
beforeEach(() => animate.mockClear());

const frames = () => animate.mock.calls[0]![0];
const timing = () => animate.mock.calls[0]![1];

describe('playSlide', () => {
  it.each([
    [{ x: 24 }, 'translateX(24px)', 'translateX(0)'],
    [{ y: -30 }, 'translateY(-30px)', 'translateY(0)'],
    [{ scaleY: 0.4 }, 'scaleY(0.4)', 'scaleY(1)'],
    [{ y: 0, scaleY: 2 }, 'translateY(0px) scaleY(2)', 'translateY(0) scaleY(1)'],
  ])('goes from %o to its place', (from, start, end) => {
    playSlide(element, from);
    expect(frames()).toEqual([{ transform: start }, { transform: end }]);
  });

  it.each([
    [undefined, UI_DURATION_SMOOTH_MS, UI_SPRING_SMOOTH],
    ['snappy' as const, UI_DURATION_SNAPPY_MS, UI_SPRING_SNAPPY],
    ['short' as const, UI_DURATION_SNAPPY_MS, UI_SPRING_SMOOTH],
  ])('takes the pace %s, and leaves nothing on the element', (pace, duration, easing) => {
    playSlide(element, { y: 8 }, { pace });
    expect(timing()).toEqual({ duration, easing, fill: 'none' });
  });

  it.each(['smooth', 'snappy', 'short'] as const)(
    'holds what waits where it starts, at the pace %s',
    (pace) => {
      playSlide(element, { y: 8 }, { pace, delay: 30 });
      expect(timing()).toMatchObject({ delay: 30, fill: 'backwards' });
    },
  );
});

it('playSlideAcross leaves the transform to another slide', () => {
  playSlideAcross(element, -12);
  expect(frames()).toEqual([{ translate: '-12px' }, { translate: '0px' }]);
  expect(timing()).toEqual({ duration: UI_DURATION_SMOOTH_MS, easing: UI_SPRING_SMOOTH });
});
