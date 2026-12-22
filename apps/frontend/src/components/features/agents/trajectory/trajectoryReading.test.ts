import { describe, expect, it } from 'vitest';

import {
  atListEnd,
  clampedToEnd,
  leftListEnd,
  newStepCount,
  NO_NEWS,
  shownAnchor,
  stepsArrived,
  stepsSeen,
  topRowIndex,
} from './trajectoryReading';
import type { TrajectoryStep } from './trajectorySteps';

const steps = (keys: string) => keys.split('').map((key) => ({ key }) as TrajectoryStep);

describe('the list’s end', () => {
  it('is reached within a rounding error', () => {
    expect(atListEnd({ top: 99, max: 100 })).toBe(true);
    expect(atListEnd({ top: 90, max: 100 })).toBe(false);
  });

  it('is not left when steps are added or taken away, only when the view moves up', () => {
    const seen = { top: 100, max: 100 };
    expect(leftListEnd(seen, { top: 100, max: 400 })).toBe(false);
    expect(leftListEnd(seen, { top: 40, max: 40 })).toBe(false);
    expect(leftListEnd(seen, { top: 60, max: 100 })).toBe(true);
    expect(leftListEnd(null, { top: 0, max: 100 })).toBe(false);
  });
});

describe('a list that gets shorter', () => {
  it('takes the view to its new end, which is no scroll of the reader', () => {
    const seen = { top: 300, max: 1000 };
    expect(clampedToEnd(seen, { top: 50, max: 50 })).toBe(true);
    // Scrolled to the end, up in a shorter list, or not at all.
    expect(clampedToEnd(seen, { top: 1000, max: 1000 })).toBe(false);
    expect(clampedToEnd(seen, { top: 100, max: 800 })).toBe(false);
    expect(clampedToEnd(seen, { top: 300, max: 300 })).toBe(false);
    expect(clampedToEnd(null, { top: 0, max: 0 })).toBe(false);
  });
});

describe('the row to hold', () => {
  it('is the first one that ends below the header', () => {
    const bottoms = [10, 42, 74, 106];
    const top = (edge: number) => topRowIndex(bottoms.length, (at) => bottoms[at], edge);
    expect(top(0)).toBe(0);
    expect(top(42)).toBe(2);
    expect(top(50)).toBe(2);
    expect(top(200)).toBe(4);
  });

  it('is the next step shown when a filter leaves the one held out', () => {
    const place = { key: 'c', offset: 5 };
    expect(shownAnchor(place, steps('abcdef'), steps('abcdef'))).toEqual(place);
    expect(shownAnchor(place, steps('abcdef'), steps('af'))).toEqual({ key: 'f', offset: 5 });
    expect(shownAnchor(place, steps('abcdef'), steps('ab'))).toBeNull();
    expect(shownAnchor(place, steps('xyz'), steps('xyz'))).toBeNull();
  });
});

describe('the new steps', () => {
  const ALL = { quiet: false, oneAgent: false };
  /** Turning to one agent's list, and steps that then join it. */
  const TURN = { quiet: true, oneAgent: true };
  const ONE = { quiet: false, oneAgent: true };

  /** What is news after each list in turn, the reader being away from the end. */
  const after = (...lists: TrajectoryStep[][]) =>
    lists.reduce((news, list) => stepsArrived(news, list, ALL), NO_NEWS);

  it('are the listed ones that joined the end since the reader left it', () => {
    const news = after(steps('abc'), steps('abcdef'));
    expect(newStepCount(news, steps('abcdef'))).toBe(3);
    expect(newStepCount(news, steps('ae'))).toBe(1);
    expect(newStepCount(stepsSeen(news, steps('abcdef')), steps('abcdef'))).toBe(0);
  });

  it('are not the steps of a first list, of a list that shares none, or above the last known', () => {
    expect(newStepCount(after(steps('abc')), steps('abc'))).toBe(0);
    expect(newStepCount(after(steps('abc'), steps('xyz')), steps('xyz'))).toBe(0);
    expect(newStepCount(after(steps('abc'), steps('xyabc')), steps('xyabc'))).toBe(0);
  });

  it('stay the same ones while the list shows one agent’s steps and then every agent’s', () => {
    const away = after(steps('abc'), steps('abcde'));
    const one = stepsSeen(stepsArrived(away, steps('bd'), TURN), steps('bd'));
    // Step d was read in the agent's list; e was not.
    const all = stepsArrived(one, steps('abcde'), ALL);
    expect(newStepCount(all, steps('abcde'))).toBe(1);
    const nothing = stepsArrived(after(steps('abcde')), steps('bd'), TURN);
    expect(newStepCount(stepsArrived(nothing, steps('abcde'), ALL), steps('abcde'))).toBe(0);
  });

  it('are those that joined every agent’s list while one agent’s was read', () => {
    let news = stepsArrived(after(steps('abc')), steps('b'), TURN);
    // The agent's step g came after others' d, e and f, and was read.
    news = stepsSeen(stepsArrived(news, steps('bg'), ONE), steps('bg'));
    expect(newStepCount(news, steps('bg'))).toBe(0);
    news = stepsArrived(news, steps('abcdefgh'), ALL);
    expect(newStepCount(news, steps('abcdefgh'))).toBe(4);
  });

  it('are not the steps of every agent’s list when it was never shown', () => {
    const one = stepsArrived(NO_NEWS, steps('b'), TURN);
    expect(newStepCount(stepsArrived(one, steps('abcd'), ALL), steps('abcd'))).toBe(0);
  });

  it('stay new when a list that leaves them out is read to its end', () => {
    const news = stepsSeen(after(steps('abc'), steps('abcde')), steps('bd'));
    expect(newStepCount(news, steps('abcde'))).toBe(1);
  });

  it('are still counted when a streamed answer is complete, which changes its key', () => {
    const answer = (key: string, ...records: number[]) =>
      ({ key, kind: 'assistant', sourceEvents: records.map((id) => ({ id })) }) as TrajectoryStep;
    const streamed = answer('preview:p', 5, 6);
    const complete = answer('assistant:m', 5, 6, 7);

    const read = after([...steps('ab'), streamed], [...steps('ab'), complete, ...steps('cd')]);
    expect(newStepCount(read, [complete, ...steps('cd')])).toBe(2);
    const arrived = after(steps('ab'), [...steps('abc'), streamed], [...steps('abc'), complete]);
    expect(newStepCount(arrived, [...steps('abc'), complete])).toBe(2);
  });
});
