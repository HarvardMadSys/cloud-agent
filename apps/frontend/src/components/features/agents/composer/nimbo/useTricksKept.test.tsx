// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { createRef } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { TRICKS, trickOf, tricksStorageKey, useTricksFound, type TricksFound } from './found';
import { Nimbo } from './Nimbo';
import { PLAYED } from './play';
import { POKES_TO_RAIN, SLEEPS_AFTER_MS } from './useNimbo';
import { TRICK_FOUND, useTricksKept, type TrickFound } from './useTricksKept';

const box = createRef<HTMLTextAreaElement>();

interface Shown {
  account?: string;
  shows?: string;
  says?: string;
  sky?: 'snow';
}

function Keeper({ account, shows, says }: Shown) {
  useTricksKept(account, shows, says);
  const [found] = useTricksFound(account);
  return <output>{Object.keys(found).join(' ')}</output>;
}

const SNOW = { sky: 'snow', heavy: false, isDay: true, temperatureC: -2, windKmh: 4 } as const;

function page({ account = 'reader', sky, ...shown }: Shown = {}) {
  return (
    <LocaleProvider>
      <textarea ref={box} aria-label="Task" />
      <Nimbo taskBox={box} weather={sky ? SNOW : undefined} />
      <Keeper account={account} {...shown} />
    </LocaleProvider>
  );
}

const nimbo = () => screen.getByRole('button', { name: 'Play with Nimbo' });
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const kept = (account = 'reader'): TricksFound =>
  JSON.parse(localStorage.getItem(tricksStorageKey(account)) ?? '{}');
const shown = () => document.querySelector('output')!.textContent;
/** What watches its button hears of a change a moment after it. */
const noticed = () => act(async () => {});
const plays = (how: string) =>
  act(() => void nimbo().dispatchEvent(new CustomEvent(PLAYED, { bubbles: true, detail: how })));

let told: TrickFound[] = [];
const heard = (event: Event) => told.push((event as CustomEvent<TrickFound>).detail);
let hidden = vi.spyOn(document, 'hidden', 'get');

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date(2026, 5, 15, 12));
  localStorage.clear();
  told = [];
  hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  document.addEventListener(TRICK_FOUND, heard);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    new DOMRect(300, 300, 74, 64),
  );
});
afterEach(() => {
  document.removeEventListener(TRICK_FOUND, heard);
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('which reactions are tricks', () => {
  it('are the glad and the playful ones', () => {
    expect(trickOf('prompt.long')).toBe('long');
    expect(trickOf('prompt.veryLong')).toBe('long');
    expect(trickOf('prompt.paste')).toBe('paste');
    expect(trickOf('prompt.name')).toBe('name');
    expect(trickOf('prompt.polite')).toBe('polite');
    expect(trickOf('prompt.cleared')).toBe('cleared');
    expect(trickOf('file.caught')).toBe('file');
    expect(trickOf('reasoning.deepest')).toBe('reading');
    expect(trickOf('reasoning.deepest.said')).toBe('reading');
    expect(trickOf('theme.blink')).toBe('theme');
    expect(trickOf('task.running')).toBe('juggling');
    expect(trickOf('time.late.2026-06-15')).toBe('nightcap');
    expect(trickOf('time.newYear.eve')).toBe('partyHat');
    expect(trickOf('time.back')).toBe('back');
    expect(trickOf('time.milestone.100')).toBe('milestone');
  });

  it('are none that report trouble, or that puzzle over what the reader wrote', () => {
    for (const trouble of [
      'load.busy',
      'load.full',
      'offline',
      'start.failed',
      'task.ended',
      'file.refused',
      'file.over',
      'prompt.nothing',
      'prompt.signs',
      'visit.back',
      'time.hello',
      'tricks.kept',
      undefined,
    ]) {
      expect(trickOf(trouble)).toBeUndefined();
    }
  });
});

describe('a trick is found', () => {
  it('when the engine shows the reaction, with the day and nothing else', () => {
    const { rerender } = render(page());
    expect(kept()).toEqual({});
    rerender(page({ shows: 'prompt.paste' }));
    expect(kept()).toEqual({ paste: '2026-06-15' });
    expect(told).toEqual([{ trick: 'paste', count: 1 }]);
  });

  it('when the engine says its line', () => {
    const { rerender } = render(page({ shows: 'task.running' }));
    rerender(page({ shows: 'task.running', says: 'time.back' }));
    expect(kept()).toEqual({ juggling: '2026-06-15', back: '2026-06-15' });
    expect(told.map(({ count }) => count)).toEqual([1, 2]);
  });

  it('once: the day it was first found stays, and the page is told of it once', () => {
    const { rerender } = render(page({ shows: 'prompt.name' }));
    vi.setSystemTime(new Date(2026, 5, 20, 12));
    rerender(page());
    rerender(page({ shows: 'prompt.name' }));
    expect(kept()).toEqual({ name: '2026-06-15' });
    expect(told).toHaveLength(1);
  });

  it('never when it shows trouble', () => {
    const { rerender } = render(page({ shows: 'load.busy', says: 'load.busy' }));
    rerender(page({ shows: 'offline', says: 'task.ended' }));
    expect(localStorage.getItem(tricksStorageKey('reader'))).toBeNull();
    expect(told).toEqual([]);
  });

  it.each(['poke', 'spin', 'stroke', 'tickle', 'fling', 'dizzy'])(
    'when it tells of a %s',
    (how) => {
      render(page());
      plays(how);
      expect(Object.keys(kept())).toEqual([how]);
    },
  );

  it('by a real poke, a stroke and a pick-up', async () => {
    render(page());
    await act(async () => void (await import('./play')));
    fireEvent.click(nimbo());
    expect(Object.keys(kept())).toEqual(['poke']);
    pass(2_000);
    for (const clientX of [10, 30, 10, 30, 10, 30]) {
      fireEvent.pointerMove(nimbo(), { pointerId: 1, clientX, clientY: 10 });
    }
    expect(Object.keys(kept())).toEqual(['poke', 'stroke']);
    fireEvent.pointerDown(nimbo(), { pointerId: 1, button: 0, clientX: 0, clientY: 0 });
    fireEvent.pointerMove(nimbo(), { pointerId: 1, button: 0, clientX: 40, clientY: -30 });
    await noticed();
    expect(Object.keys(kept())).toEqual(['poke', 'stroke', 'pickup']);
  });

  it('by its rain after fast pokes, and by its sleep', async () => {
    render(page());
    await act(async () => void (await import('./play')));
    for (let poke = 0; poke < POKES_TO_RAIN; poke += 1) fireEvent.click(nimbo());
    expect(nimbo()).toHaveAttribute('data-mood', 'stormy');
    await noticed();
    expect(kept().rain).toBe('2026-06-15');
    pass(6_000);
    pass(2 * SLEEPS_AFTER_MS);
    expect(nimbo()).toHaveAttribute('data-mood', 'asleep');
    await noticed();
    expect(kept().asleep).toBe('2026-06-15');
  });

  it('by the weather it wears, also when that comes later', async () => {
    const { rerender } = render(page());
    expect(kept().weather).toBeUndefined();
    rerender(page({ sky: 'snow' }));
    await noticed();
    expect(kept()).toEqual({ weather: '2026-06-15' });
  });

  it('ignores play it has no trick for', () => {
    render(page());
    plays('toString');
    plays('held');
    expect(kept()).toEqual({});
  });
});

describe('what is kept', () => {
  it('is nothing in a tab that is not in view, until the reader sees it there', () => {
    hidden.mockReturnValue(true);
    render(page({ shows: 'task.running' }));
    plays('fling');
    expect(kept()).toEqual({});
    hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    expect(kept()).toEqual({ juggling: '2026-06-15' });
  });

  it('is kept apart for each account', () => {
    const { rerender } = render(page({ shows: 'prompt.paste' }));
    expect(shown()).toBe('paste');
    rerender(page({ account: 'other' }));
    expect(shown()).toBe('');
    plays('tickle');
    expect(kept('other')).toEqual({ tickle: '2026-06-15' });
    expect(kept()).toEqual({ paste: '2026-06-15' });
  });

  it('is nothing without an account', () => {
    render(
      <LocaleProvider>
        <Nimbo />
        <Keeper shows="prompt.paste" />
      </LocaleProvider>,
    );
    plays('tickle');
    expect(localStorage.length).toBe(0);
    expect(told).toEqual([]);
  });

  it('costs the page nothing in a browser that refuses to store it, and lasts the visit', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
    });
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('The operation is insecure.', 'SecurityError');
    });
    const { rerender } = render(page({ shows: 'prompt.paste' }));
    expect(() => plays('tickle')).not.toThrow();
    rerender(page({ says: 'time.back' }));
    expect(shown()).toBe('paste tickle back');
    // What the visit kept goes with it (`storedSetting.ts`).
    act(() => void window.dispatchEvent(new StorageEvent('storage', { key: null })));
  });

  it('reads past what is not a trick, and past text that is no list', () => {
    localStorage.setItem(
      tricksStorageKey('reader'),
      JSON.stringify({ poke: '2026-06-01', busy: '2026-06-01', spin: 3, prompt: 'my text' }),
    );
    const { unmount } = render(page());
    expect(shown()).toBe('poke');
    unmount();
    localStorage.setItem(tricksStorageKey('reader'), 'not a list');
    render(page());
    expect(shown()).toBe('');
  });

  it('names each trick once', () => {
    expect(new Set(TRICKS).size).toBe(TRICKS.length);
  });
});

it('notes a hat and what it juggles under it, which show together', () => {
  render(page({ shows: 'time.late.2026-06-15+task.running' }));
  expect(Object.keys(kept()).sort()).toEqual(['juggling', 'nightcap']);
});
