// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  forgetOfflineLine,
  OFFLINE_AFTER_MS,
  OFFLINE_SAID_EVERY_MS,
  useOfflineShown,
} from './offline';

const shell = vi.hoisted(() => ({ reconnecting: false }));
vi.mock('@/lib/api/serverReach', () => ({ isReconnecting: () => shell.reconnecting }));

const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const goes = (way: 'offline' | 'online') => act(() => void window.dispatchEvent(new Event(way)));

beforeEach(() => {
  vi.useFakeTimers();
  shell.reconnecting = false;
  forgetOfflineLine();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('shows nothing for a connection that is back within two seconds', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS - 1);
  expect(result.current).toBeNull();
  goes('online');
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toBeNull();
});

it('is sad while the connection is lost, and glad when it is back, with a line for each', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  const lost = result.current;
  expect(lost).toMatchObject({ mood: 'sad', says: 'nimbo.offline', informs: true });
  expect(lost?.moodMs).toBeUndefined();
  pass(60_000);
  expect(result.current).toBe(lost);
  goes('online');
  expect(result.current).toMatchObject({
    mood: 'happy',
    moodMs: 1_800,
    says: 'nimbo.online',
    informs: true,
  });
});

it('starts sad on a page that opens without a connection', () => {
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
  const { result } = renderHook(() => useOfflineShown());
  expect(result.current).toBeNull();
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
});

it('leaves the words to the page’s own notice when that is up', () => {
  shell.reconnecting = true;
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(result.current?.says).toBeUndefined();
  goes('online');
  expect(result.current).toMatchObject({ mood: 'happy' });
  expect(result.current?.says).toBeUndefined();
});

it('does not say it again on a connection that comes and goes', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  goes('online');
  pass(30_000);
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(result.current?.says).toBeUndefined();
  goes('online');
  expect(result.current?.says).toBeUndefined();
  pass(OFFLINE_SAID_EVERY_MS);
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  expect(result.current?.says).toBe('nimbo.offline');
});

it('takes back its word that the connection is back when it goes again', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  goes('online');
  expect(result.current?.says).toBe('nimbo.online');
  goes('offline');
  expect(result.current).toBeNull();
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
});
