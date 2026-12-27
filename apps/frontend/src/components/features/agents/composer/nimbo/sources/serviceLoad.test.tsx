// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { BAND } from '../reactions';
import type { ServiceLoad } from '../useServiceLoad';
import { forgetFullLine, FULL_SAID_EVERY_MS, useLoadShown } from './serviceLoad';

/** `level` is what the hook says; `failed` says the last read gave no answer. */
const service = vi.hoisted(() => ({ level: 'normal' as string, failed: false }));
vi.mock('../useServiceLoad', () => ({
  SERVICE_LOAD_KEY: ['service-load'],
  useServiceLoad: () => service.level,
}));
vi.mock('@/lib/query/appQueryClient', () => ({
  appQueryClient: {
    getQueryData: () => (service.failed ? 'full' : service.level),
    getQueryState: () => ({ status: service.failed ? 'error' : 'success' }),
  },
}));

function shown() {
  const hook = renderHook(() => useLoadShown());
  const at = (level: ServiceLoad) => {
    service.level = level;
    hook.rerender();
    return hook.result.current;
  };
  return { hook, at };
}

beforeEach(() => {
  vi.useFakeTimers();
  service.level = 'normal';
  service.failed = false;
  forgetFullLine();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('shows nothing at a normal load that was never anything else', () => {
  const { hook } = shown();
  expect(hook.result.current).toBeNull();
});

it('is busy for as long as the load is, as one happening, and says so in a line that informs', () => {
  const { hook, at } = shown();
  const busy = at('busy');
  expect(busy).toMatchObject({
    id: 'load.busy',
    mood: 'busy',
    says: 'nimbo.load.busy',
    informs: true,
  });
  expect(busy?.moodMs).toBeUndefined();
  expect(busy?.wears).toBeUndefined();
  expect(busy?.repeats).toBeUndefined();
  expect(busy?.priority).toBeGreaterThanOrEqual(BAND.SERVICE);
  act(() => vi.advanceTimersByTime(60_000));
  hook.rerender();
  expect(hook.result.current).toBe(busy);
});

it('sits beside a stack of papers when full', () => {
  const { at } = shown();
  expect(at('full')).toMatchObject({
    id: 'load.full',
    mood: 'busy',
    wears: 'papers',
    says: 'nimbo.load.full',
    informs: true,
    repeats: true,
  });
});

it('is glad for a moment when the load is back to normal, and says nothing', () => {
  const { hook, at } = shown();
  at('busy');
  const relief = at('normal');
  expect(relief).toMatchObject({ mood: 'happy', moodMs: 1_800 });
  expect(relief?.says).toBeUndefined();
  act(() => vi.advanceTimersByTime(1_800));
  expect(hook.result.current).toBeNull();
});

it('is not glad when the level is normal only because it could not be read', () => {
  const { at } = shown();
  at('full')?.onSaid?.();
  service.failed = true;
  expect(at('normal')).toBeNull();
  // Nor does that count as a normal time between two lines.
  service.failed = false;
  vi.advanceTimersByTime(FULL_SAID_EVERY_MS);
  expect(at('full')).toMatchObject({ wears: 'papers', says: undefined });
});

it('drops its relief when the load comes straight back', () => {
  const { at } = shown();
  at('busy');
  at('normal');
  expect(at('busy')).toMatchObject({ id: 'load.busy', mood: 'busy' });
});

it('says it is full again only after a normal time between, and ten minutes', () => {
  const { at } = shown();
  const first = at('full');
  expect(first?.says).toBe('nimbo.load.full');
  first?.onSaid?.();
  // From full to busy and back, it was never normal.
  at('busy');
  act(() => vi.advanceTimersByTime(FULL_SAID_EVERY_MS));
  expect(at('full')).toMatchObject({ mood: 'busy', wears: 'papers', says: undefined });
  // Normal between, but too soon after the line.
  forgetFullLine();
  const second = at('normal') && at('full');
  expect(second?.says).toBe('nimbo.load.full');
  second?.onSaid?.();
  at('normal');
  act(() => vi.advanceTimersByTime(FULL_SAID_EVERY_MS - 1_000));
  expect(at('full')).toMatchObject({ wears: 'papers', says: undefined });
  at('normal');
  act(() => vi.advanceTimersByTime(1_000));
  const third = at('full');
  expect(third?.says).toBe('nimbo.load.full');
  // A new happening, which the engine lets speak again.
  expect(third).not.toBe(second);
});

it('holds nothing back for a line that was made and never said', () => {
  const { at } = shown();
  // Full, with the line made, but the reader left before it could be said.
  expect(at('full')?.says).toBe('nimbo.load.full');
  // Full again at once, without a normal time between: the line is still owed.
  at('busy');
  expect(at('full')?.says).toBe('nimbo.load.full');
});
