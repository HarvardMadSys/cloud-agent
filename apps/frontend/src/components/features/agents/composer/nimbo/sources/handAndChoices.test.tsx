// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { nimboEn } from '@/lib/i18n/dictionaries/nimbo';
import { BAND } from '../reactions';
import { isDeepest, useDeepThought, type NimboReasoning } from './deepThought';
import { PLAYED } from '../play';
import { usePlayLines } from './playLines';
import { BLINKS_MS, useThemeChange } from './themeChange';

const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  document.documentElement.classList.remove('dark');
});

const offer = (...levels: string[]) => ({ status: 'supported' as const, levels, reason: '' });

describe('the highest reasoning level', () => {
  it('is the most of what the model offers', () => {
    expect(isDeepest({ effort: 'max', offer: offer('low', 'medium', 'high', 'max') })).toBe(true);
    expect(isDeepest({ effort: 'high', offer: offer('low', 'medium', 'high') })).toBe(true);
    expect(isDeepest({ effort: 'xhigh', offer: offer('xhigh', 'low', 'high') })).toBe(true);
    expect(isDeepest({ effort: 'high', offer: offer('low', 'high', 'xhigh') })).toBe(false);
    expect(isDeepest({ effort: 'medium', offer: offer('low', 'medium', 'high') })).toBe(false);
  });

  it('is never Auto, a level the model does not offer, or a model without levels', () => {
    expect(isDeepest({ effort: '', offer: offer('low', 'high') })).toBe(false);
    expect(isDeepest({ effort: 'max', offer: offer('low', 'high') })).toBe(false);
    expect(isDeepest({ effort: 'high', offer: null })).toBe(false);
    expect(isDeepest({ effort: 'high', offer: { ...offer(), status: 'unsupported' } })).toBe(false);
    expect(isDeepest({ effort: 'high', offer: { ...offer('high'), status: 'unknown' } })).toBe(
      false,
    );
  });

  it('ranks a level it has no name for below the ones it knows', () => {
    expect(isDeepest({ effort: 'deep', offer: offer('quick', 'deep') })).toBe(true);
    expect(isDeepest({ effort: 'quick', offer: offer('quick', 'deep') })).toBe(false);
    expect(isDeepest({ effort: 'high', offer: offer('quick', 'high') })).toBe(true);
  });

  const reads = (start: NimboReasoning | undefined) =>
    renderHook(({ reasoning }) => useDeepThought(reasoning), {
      initialProps: { reasoning: start },
    });

  it('has it read a book for as long as it is chosen, and say so at the change', () => {
    const levels = offer('low', 'high', 'max');
    const { result, rerender } = reads({ effort: 'high', offer: levels });
    expect(result.current).toBeNull();
    rerender({ reasoning: { effort: 'max', offer: levels } });
    expect(result.current).toMatchObject({ wears: 'book' });
    expect(result.current?.mood).toBeUndefined();
    expect(nimboEn[result.current!.says as keyof typeof nimboEn]).toBeTruthy();
    expect(result.current!.priority).toBeGreaterThanOrEqual(BAND.AMBIENT);
    expect(result.current!.priority).toBeLessThan(BAND.PROMPT);
    pass(60_000);
    expect(result.current).toMatchObject({ id: 'reasoning.deepest', wears: 'book' });
    expect(result.current?.says).toBeUndefined();
    rerender({ reasoning: { effort: 'low', offer: levels } });
    expect(result.current).toBeNull();
  });

  it('says nothing of a level that was chosen before the page came', () => {
    const { result, rerender } = reads({ effort: 'max', offer: null });
    expect(result.current).toBeNull();
    rerender({ reasoning: { effort: 'max', offer: offer('low', 'max') } });
    expect(result.current).toMatchObject({ id: 'reasoning.deepest', wears: 'book' });
    expect(result.current?.says).toBeUndefined();
  });

  it('holds no book on a page without the choice', () => {
    expect(reads(undefined).result.current).toBeNull();
  });
});

describe('a change of theme', () => {
  const dark = (on: boolean) =>
    act(async () => {
      document.documentElement.classList.toggle('dark', on);
      // The observer hears of it after the change.
      await Promise.resolve();
    });

  it('has it blink twice, then amazed at the dark and glad of the light', async () => {
    const { result } = renderHook(() => useThemeChange());
    expect(result.current).toBeNull();
    await dark(true);
    expect(result.current).toMatchObject({ wears: 'blink' });
    expect(result.current?.mood).toBeUndefined();
    pass(BLINKS_MS);
    expect(result.current).toMatchObject({ mood: 'amazed', moodMs: 1_200 });
    expect(result.current?.says).toBeUndefined();
    pass(1_200);
    expect(result.current).toBeNull();
    await dark(false);
    pass(BLINKS_MS);
    expect(result.current).toMatchObject({ mood: 'happy', moodMs: 1_200 });
    expect(result.current?.says).toBeUndefined();
  });

  it('is not another class on the root, or the theme the page came with', async () => {
    document.documentElement.classList.add('dark');
    const { result } = renderHook(() => useThemeChange());
    await act(async () => {
      document.documentElement.classList.add('resizing');
      await Promise.resolve();
    });
    pass(BLINKS_MS);
    expect(result.current).toBeNull();
    document.documentElement.classList.remove('resizing');
  });
});

describe('what it says of the reader’s play', () => {
  const play = (how: string) =>
    act(() => {
      document.body.dispatchEvent(new CustomEvent(PLAYED, { bubbles: true, detail: how }));
    });

  it.each(['tickle', 'fling', 'dizzy'] as const)('has a word for a %s', (how) => {
    const { result } = renderHook(() => usePlayLines());
    expect(result.current).toBeNull();
    play(how);
    expect(result.current).toMatchObject({ id: `play.${how}`, priority: BAND.PLAY });
    expect(result.current?.mood).toBeUndefined();
    expect(result.current?.informs).toBeUndefined();
    expect(result.current!.says).toMatch(new RegExp(`^nimbo\\.says\\.${how}\\.[123]$`));
  });

  it('has none for any other play', () => {
    const { result } = renderHook(() => usePlayLines());
    play('poke');
    play('held');
    play('constructor');
    expect(result.current).toBeNull();
  });

  it('keeps every line of this set within what a bubble holds', () => {
    const lines = Object.entries(nimboEn).filter(([key]) =>
      /^nimbo\.says\.(tickle|fling|dizzy|deepThought)\./.test(key),
    );
    expect(lines).toHaveLength(12);
    for (const [, line] of lines) {
      expect(line.length).toBeLessThanOrEqual(70);
      expect(line).not.toMatch(/the service|the server|Cloud Agent|!!|[≈≥]/i);
    }
  });
});
