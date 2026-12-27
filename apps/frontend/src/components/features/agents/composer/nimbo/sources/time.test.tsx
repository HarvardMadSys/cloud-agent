// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, renderHook } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { taskList } from '../../../taskList';
import { nextLocalTime } from '../localClock';
import NimboMind from '../NimboMind';
import { BAND, forgetNimboLines, MOMENT_WAITS_MS } from '../reactions';
import { seenStorageKey, type NimboSeen } from '../seen';
import { LIST_READ_AGAIN_MS, useArrival } from './arrival';
import { AWAY_MS, useBackAfterAway } from './backAfterAway';
import { DATED_LINE_AFTER_MS } from './dated';
import { useLateNight } from './lateNight';
import { useNewYear } from './newYear';

const HOUR = 60 * 60_000;
const DAY = 24 * HOUR;
const taskBox = createRef<HTMLTextAreaElement>();
const room = { account: 'reader', taskBox };

const at = (year: number, month: number, date: number, hour = 0, minute = 0) =>
  vi.setSystemTime(new Date(year, month, date, hour, minute));
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const seen = (): NimboSeen => JSON.parse(localStorage.getItem(seenStorageKey('reader')) ?? '{}');
const remember = (memory: NimboSeen) =>
  localStorage.setItem(seenStorageKey('reader'), JSON.stringify(memory));
/** As the sidebar tells of an answer to its read: so many tasks, the last moved so long ago. */
function tasks(count?: number, movedAgo?: number) {
  act(() => {
    const moved = movedAgo === undefined ? null : new Date(Date.now() - movedAgo).toISOString();
    taskList.projects =
      count === undefined
        ? undefined
        : [{ task_count: count, last_activity_at: moved }, { task_count: 0 }];
    taskList.changed?.();
  });
}
/** A dated line is offered a moment after the page shows, behind a greeting. */
const settle = () => pass(DATED_LINE_AFTER_MS);
/** As the engine does when it says the line. */
const say = (reaction: { onSaid?: () => void } | null) => act(() => reaction!.onSaid!());

const hidden = vi.spyOn(document, 'hidden', 'get');
function turn(away: boolean) {
  hidden.mockReturnValue(away);
  act(() => void document.dispatchEvent(new Event('visibilitychange')));
}

beforeEach(() => {
  vi.useFakeTimers();
  at(2026, 5, 15, 12);
  hidden.mockReturnValue(false);
  vi.spyOn(Math, 'random').mockReturnValue(0);
  forgetNimboLines();
});
afterEach(() => {
  cleanup();
  tasks();
  localStorage.clear();
  vi.useRealTimers();
});

describe('the local clock', () => {
  it('finds the next of its times today or tomorrow', () => {
    const night = [
      [0, 30],
      [5, 0],
    ] as const;
    expect(nextLocalTime(new Date(2026, 5, 15, 0, 29), night)).toBe(+new Date(2026, 5, 15, 0, 30));
    expect(nextLocalTime(new Date(2026, 5, 15, 0, 30), night)).toBe(+new Date(2026, 5, 15, 5));
    expect(nextLocalTime(new Date(2026, 5, 15, 12), night)).toBe(+new Date(2026, 5, 16, 0, 30));
    // Over the end of a month and of a year.
    expect(nextLocalTime(new Date(2026, 11, 31, 23, 30), night)).toBe(+new Date(2027, 0, 1, 0, 30));
  });
});

describe('late at night', () => {
  it('wears the nightcap from 00:30 to 05:00 and has one line', () => {
    at(2026, 5, 15, 0, 29);
    const { result } = renderHook(() => useLateNight(room));
    expect(result.current).toBeNull();
    // The cap goes on at the minute, on a page that was open before.
    pass(60_000);
    expect(result.current).toMatchObject({ wears: 'nightcap' });
    expect(result.current).toMatchObject({
      id: 'time.late.2026-06-15',
      wears: 'nightcap',
      says: 'nimbo.time.late.light',
      priority: BAND.AMBIENT,
    });
    expect(result.current!.mood).toBeUndefined();
    expect(result.current!.informs).toBeUndefined();
    // A line that has waited six seconds for its turn is not said on this visit.
    pass(MOMENT_WAITS_MS);
    const worn = result.current;
    expect(worn).toMatchObject({ id: 'time.late.2026-06-15', wears: 'nightcap', keepsOn: true });
    expect(worn!.says).toBeUndefined();
    pass(4 * HOUR + 29 * 60_000 - MOMENT_WAITS_MS);
    // One state for the rest of the night: the same object.
    expect(result.current).toBe(worn);
    pass(60_000);
    expect(result.current).toBeNull();
  });

  it('offers the line that had to wait again when the page is next opened', () => {
    at(2026, 5, 15, 1);
    const first = renderHook(() => useLateNight(room));
    // The cap at once, the line a moment later: a greeting goes first.
    expect(first.result.current).toMatchObject({ wears: 'nightcap' });
    expect(first.result.current!.says).toBeUndefined();
    settle();
    expect(first.result.current!.says).toBeDefined();
    pass(MOMENT_WAITS_MS);
    expect(first.result.current!.says).toBeUndefined();
    // Nor when the tab comes back into view.
    turn(true);
    turn(false);
    settle();
    expect(first.result.current!.says).toBeUndefined();
    expect(seen().late).toBeUndefined();
    first.unmount();
    const next = renderHook(() => useLateNight(room));
    settle();
    expect(next.result.current!.says).toBeDefined();
  });

  it('says nothing more in the same night after a reload, and speaks again the next night', () => {
    at(2026, 5, 15, 1);
    const first = renderHook(() => useLateNight(room));
    expect(seen().late).toBeUndefined();
    settle();
    say(first.result.current);
    expect(seen().late).toBe('2026-06-15');
    first.unmount();
    at(2026, 5, 15, 3);
    const again = renderHook(() => useLateNight(room));
    settle();
    expect(again.result.current).toMatchObject({ wears: 'nightcap' });
    expect(again.result.current!.says).toBeUndefined();
    // Left open over the day.
    pass(22 * HOUR);
    expect(again.result.current).toMatchObject({ id: 'time.late.2026-06-16' });
    expect(again.result.current!.says).toBeDefined();
  });

  it('offers the line again to a reader who left before it was said', () => {
    at(2026, 5, 15, 1);
    const first = renderHook(() => useLateNight(room));
    settle();
    expect(first.result.current!.says).toBeDefined();
    first.unmount();
    const next = renderHook(() => useLateNight(room));
    settle();
    expect(next.result.current!.says).toBeDefined();
  });

  it('keeps the line for a tab that is in view', () => {
    at(2026, 5, 15, 0, 29);
    hidden.mockReturnValue(true);
    const { result } = renderHook(() => useLateNight(room));
    pass(60_000);
    expect(result.current).toMatchObject({ wears: 'nightcap' });
    expect(result.current!.says).toBeUndefined();
    turn(false);
    settle();
    expect(result.current).toMatchObject({ wears: 'nightcap', says: 'nimbo.time.late.light' });
  });

  it('follows the clock when the tab is shown again', () => {
    at(2026, 5, 15, 22);
    const { result } = renderHook(() => useLateNight(room));
    turn(true);
    // A sleeping computer rang no timer.
    vi.clearAllTimers();
    at(2026, 5, 16, 2);
    turn(false);
    expect(result.current).toMatchObject({ wears: 'nightcap' });
  });

  it('has no line for a reader who is not signed in', () => {
    at(2026, 5, 15, 2);
    const { result } = renderHook(() => useLateNight({ taskBox }));
    settle();
    expect(result.current).toMatchObject({ wears: 'nightcap' });
    expect(result.current!.says).toBeUndefined();
  });

  it('wears nothing by day', () => {
    for (const [hour, minute] of [
      [0, 0],
      [5, 0],
      [12, 0],
      [23, 59],
    ] as const) {
      at(2026, 5, 15, hour, minute);
      const { result, unmount } = renderHook(() => useLateNight(room));
      expect(result.current).toBeNull();
      unmount();
    }
  });
});

describe('the new year', () => {
  it('puts the hat on an hour before, and has its wish when the year turns', () => {
    at(2026, 11, 31, 22, 59);
    const { result } = renderHook(() => useNewYear(room));
    expect(result.current).toBeNull();
    pass(60_000);
    expect(result.current).toMatchObject({ id: 'time.newYear.eve', wears: 'partyHat' });
    expect(result.current!.says).toBeUndefined();
    pass(HOUR);
    expect(result.current).toMatchObject({
      id: 'time.newYear.2027',
      wears: 'partyHat',
      says: 'nimbo.time.newYear',
    });
    // Over the nightcap.
    expect(result.current!.priority).toBeGreaterThan(BAND.AMBIENT);
    expect(result.current!.priority).toBeLessThan(BAND.PROMPT);
    pass(DAY - 1);
    expect(result.current).toMatchObject({ wears: 'partyHat' });
    pass(1);
    expect(result.current).toBeNull();
  });

  it('wishes each account a happy new year once a year', () => {
    at(2027, 0, 1, 9);
    const first = renderHook(() => useNewYear(room));
    settle();
    expect(first.result.current!.says).toBe('nimbo.time.newYear');
    say(first.result.current);
    first.unmount();
    at(2027, 0, 1, 15);
    const again = renderHook(() => useNewYear(room));
    settle();
    expect(again.result.current).toMatchObject({ wears: 'partyHat' });
    expect(again.result.current!.says).toBeUndefined();
    again.unmount();
    const other = renderHook(() => useNewYear({ account: 'another', taskBox }));
    settle();
    expect(other.result.current!.says).toBe('nimbo.time.newYear');
    other.unmount();
    at(2028, 0, 1, 9);
    const nextYear = renderHook(() => useNewYear(room));
    settle();
    expect(nextYear.result.current).toMatchObject({ id: 'time.newYear.2028' });
    expect(nextYear.result.current!.says).toBe('nimbo.time.newYear');
  });

  it('is no party on other days', () => {
    for (const [year, month, date, hour, minute] of [
      [2026, 11, 30, 23, 30],
      [2026, 11, 31, 12, 0],
      [2027, 0, 2, 0, 0],
    ] as const) {
      at(year, month, date, hour, minute);
      const { result, unmount } = renderHook(() => useNewYear(room));
      expect(result.current).toBeNull();
      unmount();
    }
  });
});

describe('an arrival', () => {
  /** New task opens, in an account whose list has `count` tasks. */
  function arrive(count: number | null = 3) {
    tasks(count ?? undefined);
    return renderHook(() => useArrival(room));
  }
  const met = (memory: NimboSeen = {}) =>
    remember({ visit: Date.now(), hello: true, milestone: 0, ...memory });

  it('greets a reader who was away for three full days, with the number', () => {
    met({ visit: Date.now() - 3 * DAY });
    const { result } = arrive();
    expect(result.current).toMatchObject({
      mood: 'cheering',
      moodMs: 2_400,
      says: 'nimbo.time.back.quiet',
      values: { n: 3 },
    });
    expect(result.current!.priority).toBeGreaterThan(BAND.GREETING);
    expect(result.current!.priority).toBeLessThan(BAND.SERVICE);
    expect(result.current!.informs).toBeUndefined();
    // The visit is noted when the greeting is said.
    expect(seen().visit).toBe(Date.now() - 3 * DAY);
    say(result.current);
    expect(seen()).toMatchObject({ visit: Date.now(), hello: true });
    // The moment passes.
    pass(MOMENT_WAITS_MS + 100);
    expect(result.current).toBeNull();
  });

  it('greets the reader back at the next arrival if it could not at this one', () => {
    met({ visit: Date.now() - 3 * DAY });
    const first = arrive();
    expect(first.result.current).toMatchObject({ says: 'nimbo.time.back.quiet' });
    pass(MOMENT_WAITS_MS + 100);
    expect(first.result.current).toBeNull();
    // Nor a second time while the page stays open and in use.
    act(() => void window.dispatchEvent(new Event('keydown')));
    expect(first.result.current).toBeNull();
    first.unmount();
    expect(arrive().result.current).toMatchObject({ says: 'nimbo.time.back.quiet' });
  });

  it('counts full days', () => {
    met({ visit: Date.now() - (6 * DAY - 1) });
    expect(arrive().result.current).toMatchObject({ values: { n: 5 } });
  });

  it('does not greet a reader who was here within three days', () => {
    met({ visit: Date.now() - (3 * DAY - 1) });
    const { result } = arrive();
    expect(result.current).toBeNull();
    expect(seen().visit).toBe(Date.now());
  });

  it('does not greet a reader whose tasks moved in those days', () => {
    met({ visit: Date.now() - 8 * DAY });
    tasks(3, 2 * DAY);
    expect(renderHook(() => useArrival(room)).result.current).toBeNull();
    expect(seen().visit).toBe(Date.now());
  });

  it('counts the days from the last task that moved, when that is later', () => {
    met({ visit: Date.now() - 8 * DAY });
    tasks(3, 4 * DAY + HOUR);
    expect(renderHook(() => useArrival(room)).result.current).toMatchObject({ values: { n: 4 } });
  });

  it('waits for the task list before it greets the reader back', () => {
    met({ visit: Date.now() - 5 * DAY });
    const { result } = arrive(null);
    expect(result.current).toBeNull();
    pass(2_000);
    tasks(3);
    expect(result.current).toMatchObject({ mood: 'cheering', values: { n: 5 } });
  });

  it('says no number after thirty days', () => {
    met({ visit: Date.now() - 30 * DAY });
    const { result } = arrive();
    expect(result.current).toMatchObject({ mood: 'cheering', says: 'nimbo.time.back.drifted' });
    expect(result.current!.values).toBeUndefined();
  });

  it('greets once for each arrival', () => {
    met({ visit: Date.now() - 5 * DAY });
    const first = arrive();
    say(first.result.current);
    first.unmount();
    pass(60_000);
    expect(arrive().result.current).toBeNull();
  });

  it('moves the time of the visit at most once an hour, while the page is in use', () => {
    const from = Date.now();
    arrive();
    expect(seen().visit).toBe(from);
    pass(HOUR - 1);
    act(() => void window.dispatchEvent(new Event('keydown')));
    expect(seen().visit).toBe(from);
    pass(1);
    // Nobody uses the page: nothing is written.
    expect(seen().visit).toBe(from);
    act(() => void window.dispatchEvent(new Event('click')));
    expect(seen().visit).toBe(from + HOUR);
  });

  it('greets a reader who comes back to a tab left open for days', () => {
    met();
    const { result } = arrive();
    turn(true);
    pass(4 * DAY);
    expect(result.current).toBeNull();
    turn(false);
    // The sidebar may have to read the list again first.
    expect(result.current).toBeNull();
    pass(LIST_READ_AGAIN_MS);
    expect(result.current).toMatchObject({ mood: 'cheering', values: { n: 4 } });
  });

  it('does not greet a reader back at a tab left open, whose tasks moved meanwhile', () => {
    met();
    const { result } = arrive();
    turn(true);
    pass(4 * DAY);
    turn(false);
    // What the sidebar reads on the way back.
    tasks(4, 2 * HOUR);
    pass(LIST_READ_AGAIN_MS);
    expect(result.current).toBeNull();
    expect(seen().visit).toBe(Date.now() - LIST_READ_AGAIN_MS);
  });

  it('greets a reader back at a tab left open as soon as the list is read again', () => {
    met();
    const { result } = arrive();
    turn(true);
    pass(4 * DAY);
    turn(false);
    tasks(3, 4 * DAY);
    expect(result.current).toMatchObject({ mood: 'cheering', values: { n: 4 } });
  });

  it('is above the glad face of the same return, so that one greeting shows', () => {
    met();
    tasks(3);
    const both = renderHook(() => [useBackAfterAway(), useArrival(room)] as const);
    turn(true);
    pass(Math.max(AWAY_MS, 3 * DAY));
    turn(false);
    // With the list read again at once the two meet. Otherwise it greets after the glad face.
    tasks(3, 3 * DAY);
    const [glad, greeting] = both.result.current;
    expect(glad).toMatchObject({ mood: 'happy' });
    expect(greeting!.priority).toBeGreaterThan(glad!.priority);
    expect(greeting!.moodMs).toBeGreaterThan(glad!.moodMs!);
  });

  it('waits for a tab that opened out of view', () => {
    met({ visit: Date.now() - 5 * DAY });
    hidden.mockReturnValue(true);
    const { result } = arrive();
    expect(result.current).toBeNull();
    expect(seen().visit).toBe(Date.now() - 5 * DAY);
    turn(false);
    expect(result.current).toMatchObject({ mood: 'cheering' });
  });

  it('takes a clock that was set back for a visit, not for an absence', () => {
    met({ visit: Date.now() + 40 * DAY });
    const { result } = arrive();
    expect(result.current).toBeNull();
    expect(seen().visit).toBe(Date.now());
  });

  it('says who it is once, to an account that has a task', () => {
    const first = arrive(null);
    // Not before the tasks are known: a newcomer has the first steps on the page.
    expect(first.result.current).toBeNull();
    tasks(3);
    expect(first.result.current).toMatchObject({ mood: 'happy', says: 'nimbo.time.hello' });
    // The tasks it found are noted at once, the hello when it is said.
    expect(seen()).toMatchObject({ milestone: 0 });
    expect(seen().hello).toBeUndefined();
    say(first.result.current);
    expect(seen().hello).toBe(true);
    first.unmount();
    expect(arrive().result.current).toBeNull();
  });

  it('says who it is at the next arrival if it could not say so at this one', () => {
    const first = arrive();
    expect(first.result.current).toMatchObject({ says: 'nimbo.time.hello' });
    pass(MOMENT_WAITS_MS + 100);
    expect(first.result.current).toBeNull();
    first.unmount();
    expect(arrive().result.current).toMatchObject({ says: 'nimbo.time.hello' });
  });

  it('does not say who it is to a newcomer, nor a first visit a return', () => {
    const { result, unmount } = arrive(0);
    expect(result.current).toBeNull();
    expect(seen().hello).toBeUndefined();
    unmount();
    // After their first task it does.
    expect(arrive(1).result.current).toMatchObject({ says: 'nimbo.time.hello' });
  });

  it('does not say who it is after it greeted the reader back', () => {
    remember({ visit: Date.now() - 5 * DAY });
    const first = arrive();
    expect(first.result.current).toMatchObject({ says: 'nimbo.time.back.quiet' });
    say(first.result.current);
    first.unmount();
    expect(arrive().result.current).toBeNull();
  });

  it('notes the tasks passed before it started to count without a word', () => {
    remember({ visit: Date.now(), hello: true });
    const { result } = arrive(120);
    expect(result.current).toBeNull();
    expect(seen().milestone).toBe(100);
  });

  it.each([
    [9, 0, null],
    [10, 0, '10'],
    [49, 10, null],
    [50, 10, '50'],
    [100, 50, '100'],
    [499, 100, null],
    [500, 100, '500'],
    [1_000, 500, '1,000'],
    [5_000, 1_000, null],
    // Several passed at once: the highest, once.
    [120, 0, '100'],
    // Tasks archived since: nothing is said twice.
    [60, 100, null],
  ])('with %i tasks after cheering %i it says %s', (count, cheered, says) => {
    met({ milestone: cheered });
    const { result } = arrive(count);
    if (says === null) {
      expect(result.current).toBeNull();
      expect(seen().milestone).toBe(cheered);
      return;
    }
    expect(result.current).toMatchObject({
      mood: 'rainbow',
      says: 'nimbo.time.milestone',
      values: { n: says },
    });
    // Remembered when it is said.
    expect(seen().milestone).toBe(cheered);
    say(result.current);
    expect(seen().milestone).toBe(Number(says.replace(',', '')));
  });

  it('cheers a number of tasks on the next arrival, not while the page is open', () => {
    met();
    const first = arrive(9);
    tasks(10);
    expect(first.result.current).toBeNull();
    first.unmount();
    expect(arrive(10).result.current).toMatchObject({ says: 'nimbo.time.milestone' });
  });

  it('keeps the number for the next arrival when it greets the reader back', () => {
    met({ visit: Date.now() - 4 * DAY, milestone: 10 });
    const first = arrive(50);
    expect(first.result.current).toMatchObject({ says: 'nimbo.time.back.quiet' });
    say(first.result.current);
    expect(seen().milestone).toBe(10);
    first.unmount();
    pass(60_000);
    expect(arrive(50).result.current).toMatchObject({
      says: 'nimbo.time.milestone',
      values: { n: '50' },
    });
  });

  it('says nothing in a browser that keeps nothing, where it would say it at every visit', () => {
    const refuses = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('no room', 'QuotaExceededError');
    });
    expect(arrive().result.current).toBeNull();
    at(2027, 0, 1, 2);
    const wish = renderHook(() => useNewYear(room));
    const late = renderHook(() => useLateNight(room));
    settle();
    expect(wish.result.current).toMatchObject({ wears: 'partyHat' });
    expect(wish.result.current!.says).toBeUndefined();
    expect(late.result.current).toMatchObject({ wears: 'nightcap' });
    expect(late.result.current!.says).toBeUndefined();
    refuses.mockRestore();
  });
});

describe('with all it reacts to', () => {
  const line = () => document.querySelector('.ui-nimbo-line');
  const mind = () =>
    render(
      <LocaleProvider>
        <NimboMind account="reader" taskBox={taskBox} quiet={false} played={0} onLook={vi.fn()} />
      </LocaleProvider>,
    );

  it('says the night line once, and its hello at the next arrival when the two meet', () => {
    at(2026, 5, 15, 1);
    tasks(3);
    const first = mind();
    // One line at a time: the other waits, and is dropped unsaid.
    expect(line()).toHaveTextContent("Hi, I'm Nimbo! I float up here while we build things.");
    expect(seen()).toMatchObject({ hello: true });
    expect(seen().late).toBeUndefined();
    first.unmount();
    forgetNimboLines();

    const second = mind();
    settle();
    expect(line()).toHaveTextContent("Up late? I'll keep a light on for you.");
    expect(seen().late).toBe('2026-06-15');
    second.unmount();
    forgetNimboLines();

    mind();
    settle();
    expect(line()).not.toBeInTheDocument();
  });

  it('says a line once when the hour of the night comes twice', () => {
    const zone = process.env.TZ;
    process.env.TZ = 'America/New_York';
    try {
      // 01:30 before the clocks go back, in the night of 1 November 2026.
      vi.setSystemTime(new Date('2026-11-01T05:30:00Z'));
      expect(new Date().getHours()).toBe(1);
      met();
      mind();
      settle();
      expect(line()).toHaveTextContent("Up late? I'll keep a light on for you.");
      // Past the line and the silence after it, into the second 01:30.
      pass(HOUR);
      expect(new Date().getHours()).toBe(1);
      expect(line()).not.toBeInTheDocument();
      pass(4 * HOUR);
      expect(line()).not.toBeInTheDocument();
    } finally {
      process.env.TZ = zone;
    }
  });

  function met(memory: NimboSeen = {}) {
    remember({ visit: Date.now(), hello: true, milestone: 0, ...memory });
  }
});
