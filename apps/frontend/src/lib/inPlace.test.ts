// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { arriveInPlace, leaveAsCopy } from '@/lib/inPlace';
import { UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_DURATION_FAST_MS } from '@/lib/motion';

interface Started {
  element: Element;
  frames: Keyframe[];
  duration: number;
  /** How far the animation is, from 0 to 1. */
  progress: number;
}

/** At rest: `0` and `0px` are the same place. */
const IN_PLACE = expect.stringMatching(/^translateY\(0(px)?\)$/);

const place = { top: 30, left: 0, width: 200 };

describe('inPlace', () => {
  const animate = Element.prototype.animate;
  const matchMedia = window.matchMedia;
  let started: Started[] = [];
  let reduced = false;
  let host: HTMLElement;
  let panel: HTMLElement;

  beforeEach(() => {
    started = [];
    reduced = false;
    Element.prototype.animate = function (this: Element, frames: Keyframe[], timing: unknown) {
      const { duration } = timing as { duration: number };
      const one: Started = { element: this, frames, duration, progress: 0 };
      started.push(one);
      return {
        effect: { getComputedTiming: () => ({ progress: one.progress }) },
        finished: new Promise<void>(() => {}),
      } as unknown as Animation;
    } as unknown as Element['animate'];
    window.matchMedia = vi.fn(() => ({ matches: reduced })) as unknown as typeof matchMedia;
    host = document.createElement('div');
    panel = document.createElement('div');
    panel.textContent = 'panel';
    host.append(panel);
    document.body.append(host);
  });

  afterEach(() => {
    Element.prototype.animate = animate;
    window.matchMedia = matchMedia;
    document.body.innerHTML = '';
  });

  it('fades in as it settles, and leaves as an inert copy in its old place', () => {
    arriveInPlace(panel, host, 'p', -8);
    expect(started.map(({ frames }) => frames)).toEqual([
      [{ opacity: 0 }, { opacity: 1 }],
      [{ transform: 'translateY(-8px)' }, { transform: IN_PLACE }],
    ]);
    expect(started[0].duration).toBe(UI_DURATION_ENTER_MS);

    started[0].progress = started[1].progress = 1;
    started = [];
    panel.remove();
    const copy = leaveAsCopy(panel, host, 'p', { place, shift: -4 })!;
    expect(copy.hasAttribute('inert')).toBe(true);
    expect(copy.style.top).toBe('30px');
    expect(started.map(({ frames }) => frames)).toEqual([
      [{ opacity: 1 }, { opacity: 0 }],
      [{ transform: 'translateY(0px)' }, { transform: 'translateY(-4px)' }],
    ]);
    expect(started[0].duration).toBe(UI_DURATION_EXIT_MS);
  });

  it('turns back from what is drawn, closed half way and opened again', () => {
    arriveInPlace(panel, host, 'p', -8);
    started[0].progress = 0.5;
    started[1].progress = 0.25;
    started = [];
    panel.remove();
    leaveAsCopy(panel, host, 'p', { place, shift: -4 });
    expect(started[0].frames[0]).toEqual({ opacity: 0.5 });
    expect(started[1].frames[0]).toEqual({ transform: 'translateY(-6px)' });

    started[0].progress = started[1].progress = 0.5;
    started = [];
    host.append(panel);
    arriveInPlace(panel, host, 'p', -8);
    expect(started[0].frames[0]).toEqual({ opacity: 0.25 });
    expect(started[1].frames[0]).toEqual({ transform: 'translateY(-5px)' });
    // One thing is drawn once.
    expect(host.querySelector('[data-exit-ghost]')).toBeNull();
  });

  it('only fades with reduced motion', () => {
    reduced = true;
    arriveInPlace(panel, host, 'p', -8);
    panel.remove();
    leaveAsCopy(panel, host, 'p', { place, shift: -4 });
    expect(started.every(({ duration }) => duration === UI_DURATION_FAST_MS)).toBe(true);
    const moved = started
      .flatMap(({ frames }) => frames)
      .filter(({ transform }) => transform !== undefined);
    expect(new Set(moved.map(({ transform }) => transform)).size).toBeLessThanOrEqual(1);
  });
});
