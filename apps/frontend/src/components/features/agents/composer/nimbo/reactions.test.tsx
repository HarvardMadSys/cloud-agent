// @vitest-environment jsdom
import { useEffect, type ReactNode } from 'react';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import '@/lib/i18n/dictionaries/nimbo';
import { accountSetting } from '@/lib/storedSetting';
import {
  BAND,
  MOMENT_WAITS_MS,
  SILENCE_MS,
  forgetNimboLines,
  lineMs,
  useNimboMoment,
  useNimboReactions,
  type NimboReaction,
} from './reactions';

const wrapper = ({ children }: { children: ReactNode }) => (
  <LocaleProvider>{children}</LocaleProvider>
);

interface Given {
  sources: (NimboReaction | null)[];
  talks?: boolean;
  quiet?: boolean;
}

const shows = (given: Given) =>
  renderHook(({ sources, ...how }: Given) => useNimboReactions(sources, how), {
    wrapper,
    initialProps: given,
  });
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

/** "Partly cloudy" */
const SHORT_LINE = 'nimbo.sky.partly_cloudy';
/** "You can turn this off in My settings." */
const LONG_LINE = 'nimbo.weather.turnOff';
const SHORT_MS = lineMs('Partly cloudy');
const LONG_MS = lineMs('You can turn this off in My settings.');

beforeEach(() => {
  vi.useFakeTimers();
  forgetNimboLines();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the look of a reaction', () => {
  it('is that of the highest, and of the later of two equal ones', () => {
    const sad: NimboReaction = { id: 'a', mood: 'sad', priority: BAND.SERVICE };
    const amazed: NimboReaction = { id: 'b', mood: 'amazed', priority: BAND.PROMPT, wears: 'hat' };
    const confused: NimboReaction = { id: 'c', mood: 'confused', priority: BAND.PROMPT };
    const { result, rerender } = shows({ sources: [amazed] });
    expect(result.current).toMatchObject({ feels: 'amazed', wears: 'hat', wakeful: false });
    pass(10);
    rerender({ sources: [amazed, confused] });
    expect(result.current).toMatchObject({ feels: 'confused', wears: undefined });
    rerender({ sources: [confused, amazed, sad, null] });
    expect(result.current).toMatchObject({ feels: 'sad', wakeful: true });
    rerender({ sources: [null] });
    expect(result.current).toMatchObject({ feels: undefined, wakeful: false });
  });

  it('keeps a hat on with the face and the wear of a higher reaction, but not a book', () => {
    const cap: NimboReaction = { id: 'cap', wears: 'nightcap', keepsOn: true, priority: 200 };
    const hat: NimboReaction = { id: 'hat', wears: 'partyHat', keepsOn: true, priority: 210 };
    const book: NimboReaction = { id: 'book', wears: 'book', priority: 205 };
    const busy: NimboReaction = { id: 'busy', mood: 'busy', priority: BAND.SERVICE };
    const full: NimboReaction = { ...busy, id: 'full', wears: 'papers' };
    const { result, rerender } = shows({ sources: [cap, busy] });
    expect(result.current).toMatchObject({ feels: 'busy', wears: 'nightcap', wakeful: true });
    rerender({ sources: [cap, full] });
    expect(result.current).toMatchObject({ feels: 'busy', wears: 'nightcap+papers' });
    expect(result.current.shows).toBe('cap+full');
    rerender({ sources: [cap, book] });
    expect(result.current).toMatchObject({ feels: undefined, wears: 'nightcap+book' });
    rerender({ sources: [book, busy] });
    expect(result.current).toMatchObject({ feels: 'busy', wears: undefined });
    rerender({ sources: [cap, book, busy] });
    expect(result.current).toMatchObject({ feels: 'busy', wears: 'nightcap' });
    // One hat at a time, the higher.
    rerender({ sources: [cap, hat] });
    expect(result.current.wears).toBe('partyHat');
    rerender({ sources: [cap, hat, book] });
    expect(result.current.wears).toBe('partyHat+book');
  });

  it('is that of the line it says, over the rest of its band and under a higher one', () => {
    const juggles: NimboReaction = { id: 'juggles', wears: 'juggling2', priority: 250 };
    const reads: NimboReaction = { id: 'reads', wears: 'book', says: SHORT_LINE, priority: 201 };
    const busy: NimboReaction = { id: 'busy', mood: 'busy', priority: BAND.SERVICE };
    const { result, rerender } = shows({ sources: [juggles, reads] });
    expect(result.current.line?.reaction).toBe(reads);
    expect(result.current.wears).toBe('book');
    rerender({ sources: [juggles, reads, busy] });
    expect(result.current).toMatchObject({ feels: 'busy', wears: undefined });
    rerender({ sources: [juggles, reads] });
    pass(SHORT_MS);
    expect(result.current.line).toBeNull();
    expect(result.current.wears).toBe('juggling2');
  });

  it('lasts `moodMs` from when the reaction came, and then the next one shows', () => {
    const amazed: NimboReaction = {
      id: 'a',
      mood: 'amazed',
      moodMs: 2_000,
      priority: BAND.PROMPT,
    };
    const busy: NimboReaction = { id: 'b', mood: 'busy', priority: BAND.AMBIENT };
    const { result, rerender } = shows({ sources: [amazed, busy] });
    pass(1_900);
    expect(result.current.feels).toBe('amazed');
    pass(200);
    expect(result.current.feels).toBe('busy');
    // The same reaction again is a new happening.
    rerender({ sources: [{ ...amazed }, busy] });
    expect(result.current.feels).toBe('amazed');
  });
});

describe('a state that ends and holds again', () => {
  it('shows its mood anew, and says a line that repeats anew', () => {
    const long: NimboReaction = {
      id: 'long',
      mood: 'amazed',
      moodMs: 2_000,
      says: SHORT_LINE,
      repeats: true,
      priority: BAND.PROMPT,
    };
    const { result, rerender } = shows({ sources: [long] });
    pass(SHORT_MS + SILENCE_MS + 100);
    expect(result.current).toMatchObject({ feels: undefined, line: null });
    rerender({ sources: [null] });
    rerender({ sources: [long] });
    expect(result.current.feels).toBe('amazed');
    expect(result.current.line?.reaction).toBe(long);
  });
});

describe('what Nimbo says', () => {
  const hello: NimboReaction = { id: 'hello', says: SHORT_LINE, priority: BAND.GREETING };
  const other: NimboReaction = { id: 'other', says: LONG_LINE, priority: BAND.AMBIENT };
  const failure: NimboReaction = {
    id: 'failure',
    says: LONG_LINE,
    informs: true,
    priority: BAND.SERVICE,
  };

  it('is one line at a time, the highest first, each for its time and once', () => {
    const { result } = shows({ sources: [other, hello] });
    expect(result.current.line).toMatchObject({ reaction: hello, text: 'Partly cloudy' });
    pass(SHORT_MS - 100);
    expect(result.current.line?.reaction).toBe(hello);
    pass(200);
    expect(result.current.line).toBeNull();
    // The next waits for the silence.
    pass(SILENCE_MS - 300);
    expect(result.current.line).toBeNull();
    pass(400);
    expect(result.current.line?.reaction).toBe(other);
    pass(9_000 + SILENCE_MS + 100);
    expect(result.current.line).toBeNull();
  });

  it('stays 4 s and 60 ms for each character, and 9 s at most', () => {
    expect(lineMs('')).toBe(4_000);
    expect(lineMs('x'.repeat(10))).toBe(4_600);
    expect(lineMs('x'.repeat(200))).toBe(9_000);
  });

  it('says an id once in a visit, and again only if it repeats', () => {
    const { result, rerender } = shows({ sources: [hello] });
    pass(SHORT_MS + SILENCE_MS + 100);
    rerender({ sources: [{ ...hello }] });
    pass(100);
    expect(result.current.line).toBeNull();
    const again = { ...hello, repeats: true };
    rerender({ sources: [again] });
    expect(result.current.line?.reaction).toBe(again);
    // The same happening is not said twice.
    pass(SHORT_MS + SILENCE_MS + 100);
    expect(result.current.line).toBeNull();
    rerender({ sources: [{ ...again }] });
    expect(result.current.line).not.toBeNull();
  });

  it('waits while the pointer is over the line', () => {
    const { result } = shows({ sources: [hello] });
    pass(SHORT_MS - 500);
    act(() => result.current.hold(true));
    pass(60_000);
    expect(result.current.line).not.toBeNull();
    act(() => result.current.hold(false));
    pass(1_400);
    expect(result.current.line).not.toBeNull();
    pass(200);
    expect(result.current.line).toBeNull();
  });

  it('is sent away by `dismiss`, and stays although its source dropped it', () => {
    const { result, rerender } = shows({ sources: [hello] });
    rerender({ sources: [null] });
    pass(1_000);
    expect(result.current.line?.reaction).toBe(hello);
    act(() => result.current.dismiss());
    expect(result.current.line).toBeNull();
  });

  it('says what informs at once: in the silence, and in place of a line that does not', () => {
    const { result, rerender } = shows({ sources: [hello] });
    rerender({ sources: [hello, failure] });
    expect(result.current.line?.reaction).toBe(failure);
    pass(LONG_MS + 100);
    expect(result.current.line).toBeNull();
    const next = { ...failure, id: 'failure.next' };
    rerender({ sources: [other, next] });
    expect(result.current.line?.reaction).toBe(next);
    // A line that does not inform keeps its distance from this one too.
    pass(LONG_MS + SILENCE_MS - 500);
    expect(result.current.line).toBeNull();
    pass(600);
    expect(result.current.line?.reaction).toBe(other);
  });

  it('does not put one line that informs in place of another', () => {
    const { result, rerender } = shows({ sources: [failure] });
    const next = { ...failure, id: 'failure.next', priority: BAND.SERVICE + 1 };
    rerender({ sources: [failure, next] });
    expect(result.current.line?.reaction).toBe(failure);
    pass(9_100);
    expect(result.current.line?.reaction).toBe(next);
  });

  it('says only what informs when talking is off, and its look still changes', () => {
    const amazed = { ...hello, mood: 'amazed' as const };
    const { result, rerender } = shows({ sources: [amazed], talks: false });
    expect(result.current).toMatchObject({ feels: 'amazed', line: null });
    rerender({ sources: [amazed, failure], talks: false });
    expect(result.current.line?.reaction).toBe(failure);
    // Not said, so it is not spent: it is said once talking is on.
    pass(LONG_MS + SILENCE_MS + 100);
    rerender({ sources: [amazed], talks: true });
    expect(result.current.line?.reaction).toBe(amazed);
    rerender({ sources: [amazed], talks: false });
    expect(result.current.line).toBeNull();
  });

  it('says nothing while it is quiet, and ends its line as that starts', () => {
    const { result, rerender } = shows({ sources: [hello] });
    rerender({ sources: [hello, failure], quiet: true });
    expect(result.current.line).toBeNull();
    pass(60_000);
    expect(result.current.line).toBeNull();
    rerender({ sources: [hello, failure], quiet: false });
    expect(result.current.line?.reaction).toBe(failure);
  });
});

describe('what informs', () => {
  it('does not wait behind a higher line that does not', () => {
    const done: NimboReaction = { id: 'done', says: SHORT_LINE, priority: BAND.SERVICE + 1 };
    const load: NimboReaction = {
      id: 'load',
      says: LONG_LINE,
      informs: true,
      priority: BAND.SERVICE,
    };
    const first: NimboReaction = { id: 'first', says: SHORT_LINE, priority: BAND.AMBIENT };
    const { result, rerender } = shows({ sources: [first] });
    act(() => result.current.dismiss());
    // In the silence, with a line that must wait for its end.
    rerender({ sources: [done, load] });
    expect(result.current.line?.reaction).toBe(load);
  });

  it('comes with its mood when it had to wait for its turn', () => {
    const load: NimboReaction = {
      id: 'load',
      says: LONG_LINE,
      informs: true,
      priority: BAND.SERVICE + 1,
    };
    const done: NimboReaction = {
      id: 'done',
      mood: 'happy',
      moodMs: 1_800,
      says: SHORT_LINE,
      informs: true,
      priority: BAND.SERVICE,
    };
    const { result, rerender } = shows({ sources: [load] });
    pass(10);
    rerender({ sources: [load, done] });
    expect(result.current.feels).toBe('happy');
    pass(1_800);
    expect(result.current.feels).toBeUndefined();
    expect(result.current.line?.reaction).toBe(load);
    pass(LONG_MS);
    // Its turn: the face it has for these words, for as long as it always lasts.
    expect(result.current.line?.reaction).toBe(done);
    expect(result.current.feels).toBe('happy');
    pass(1_700);
    expect(result.current.feels).toBe('happy');
    pass(200);
    expect(result.current.feels).toBeUndefined();
  });
});

describe('a page that is left', () => {
  const long: NimboReaction = {
    id: 'long',
    mood: 'amazed',
    moodMs: 2_000,
    says: SHORT_LINE,
    priority: BAND.PROMPT,
  };

  it('has dropped its reactions, which are new on the next visit, after a silence', () => {
    const visit = shows({ sources: [long] });
    pass(3_000);
    expect(visit.result.current.feels).toBeUndefined();
    visit.unmount();
    const other: NimboReaction = { id: 'other', says: LONG_LINE, priority: BAND.PROMPT };
    const { result } = shows({ sources: [long, other] });
    expect(result.current).toMatchObject({ feels: 'amazed', line: null });
    pass(SILENCE_MS + 100);
    expect(result.current.line?.reaction).toBe(other);
  });
});

describe('with a source that draws the page again as it starts', () => {
  const { useSetting } = accountSetting<string>(
    'test.nimbo.seen.',
    (saved) => saved ?? '',
    (value) => value,
  );
  const failure: NimboReaction = {
    id: 'failure',
    says: 'nimbo.weather.turnOff',
    informs: true,
    priority: BAND.SERVICE,
  };
  const hello: NimboReaction = { id: 'hello', says: SHORT_LINE, priority: BAND.GREETING };

  it('says the first line, and keeps the second for after it', () => {
    localStorage.clear();
    const { result } = renderHook(
      () => {
        // A stored choice written from an effect draws again before the first line is in place.
        const [seen, note] = useSetting('reader');
        useEffect(() => note(() => 'yes'), [note]);
        return { seen, ...useNimboReactions([failure, hello]) };
      },
      { wrapper },
    );
    expect(result.current.seen).toBe('yes');
    expect(result.current.line?.reaction).toBe(failure);
    act(() => result.current.dismiss());
    pass(SILENCE_MS + 100);
    expect(result.current.line?.reaction).toBe(hello);
  });
});

describe('a moment', () => {
  const SAVED: NimboReaction = { id: 'saved', mood: 'happy', moodMs: 1_800, priority: BAND.PLAY };

  it('is a new happening each time it is fired, and goes when its mood has passed', () => {
    const { result } = renderHook(
      () => {
        const [moment, fire] = useNimboMoment();
        return { fire, ...useNimboReactions([moment]) };
      },
      { wrapper },
    );
    expect(result.current.feels).toBeUndefined();
    act(() => result.current.fire(SAVED));
    expect(result.current.feels).toBe('happy');
    pass(1_000);
    act(() => result.current.fire(SAVED));
    pass(1_700);
    expect(result.current.feels).toBe('happy');
    pass(200);
    expect(result.current.feels).toBeUndefined();
  });

  it('whose line could not be said in time is dropped unsaid', () => {
    const first: NimboReaction = { id: 'first', says: SHORT_LINE, priority: BAND.GREETING };
    const { result } = renderHook(
      () => {
        const [moment, fire] = useNimboMoment();
        return { fire, moment, ...useNimboReactions([first, moment]) };
      },
      { wrapper },
    );
    act(() => result.current.fire({ ...SAVED, says: LONG_LINE }));
    pass(MOMENT_WAITS_MS + 100);
    expect(result.current.moment).toBeNull();
    pass(SILENCE_MS + 10_000);
    expect(result.current.line).toBeNull();
  });

  it('whose line was said late stays for its mood', () => {
    const first: NimboReaction = {
      id: 'first',
      says: LONG_LINE,
      informs: true,
      priority: BAND.SERVICE,
    };
    const onSaid = vi.fn();
    const { result } = renderHook(
      () => {
        const [moment, fire] = useNimboMoment();
        return { fire, moment, ...useNimboReactions([first, moment]) };
      },
      { wrapper },
    );
    // Fired so that the line before it ends a moment before it would be dropped.
    pass(LONG_MS - MOMENT_WAITS_MS + 300);
    act(() => result.current.fire({ ...SAVED, says: SHORT_LINE, informs: true, onSaid }));
    pass(MOMENT_WAITS_MS - 300);
    expect(result.current.line?.text).toBe('Partly cloudy');
    expect(onSaid).toHaveBeenCalledTimes(1);
    pass(1_700);
    expect(result.current.feels).toBe('happy');
    pass(200);
    expect(result.current.feels).toBeUndefined();
  });
});
