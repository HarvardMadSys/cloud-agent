// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  forgetOfflineLine,
  OFFLINE_AFTER_MS,
  OFFLINE_SAID_AFTER_MS,
  OFFLINE_SAID_EVERY_MS,
  useOfflineShown,
} from './offline';

const shell = vi.hoisted(() => ({ reconnecting: false, unanswered: false }));
vi.mock('@/lib/api/serverReach', () => ({
  QUIET_MS: 5_000,
  isReconnecting: () => shell.reconnecting,
  readsUnanswered: () => shell.unanswered,
}));

/** From the moment its face changed until it may speak. */
const UNTIL_SAID_MS = OFFLINE_SAID_AFTER_MS - OFFLINE_AFTER_MS;

const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const goes = (way: 'offline' | 'online') => act(() => void window.dispatchEvent(new Event(way)));

beforeEach(() => {
  vi.useFakeTimers();
  shell.reconnecting = false;
  shell.unanswered = false;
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
  // Its face first: the page's own notice may still come.
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(result.current?.says).toBeUndefined();
  pass(UNTIL_SAID_MS);
  const lost = result.current;
  expect(lost).toMatchObject({ mood: 'sad', says: 'nimbo.offline', informs: true });
  expect(lost?.moodMs).toBeUndefined();
  act(() => lost?.onSaid?.());
  pass(60_000);
  expect(result.current).toBe(lost);
  goes('online');
  expect(result.current).toMatchObject({
    mood: 'happy',
    moodMs: 1_800,
    says: 'nimbo.online',
    informs: true,
  });
  // Said late, behind another line, it still has its face for as long as that lasts.
  const found = result.current;
  pass(11_000);
  act(() => found?.onSaid?.());
  pass(1_700);
  expect(result.current).toBe(found);
  pass(200);
  expect(result.current).toBeNull();
});

it('starts sad on a page that opens without a connection', () => {
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
  const { result } = renderHook(() => useOfflineShown());
  expect(result.current).toBeNull();
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
});

it('leaves the words to the page’s own notice when that is up', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  // The notice comes five seconds after the first read that got no answer.
  shell.reconnecting = true;
  pass(60_000);
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(result.current?.says).toBeUndefined();
  goes('online');
  expect(result.current).toMatchObject({ mood: 'happy' });
  expect(result.current?.says).toBeUndefined();
});

it('leaves the words to the notice that is on its way: a read has gone unanswered', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  shell.unanswered = true;
  pass(60_000);
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(result.current?.says).toBeUndefined();
});

it('is sad at once, and does not wait for the notice with its face', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(OFFLINE_SAID_AFTER_MS).toBeGreaterThan(5_000);
});

it('holds nothing back for a line that was made and never said', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_SAID_AFTER_MS);
  // Made, and not said: the reader was elsewhere.
  expect(result.current?.says).toBe('nimbo.offline');
  goes('online');
  // Nor does it say that the connection is back, of which it had said nothing.
  expect(result.current?.says).toBeUndefined();
  pass(30_000);
  goes('offline');
  pass(OFFLINE_SAID_AFTER_MS);
  expect(result.current?.says).toBe('nimbo.offline');
});

it('does not say it again on a connection that comes and goes', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_SAID_AFTER_MS);
  act(() => result.current?.onSaid?.());
  goes('online');
  pass(30_000);
  goes('offline');
  pass(OFFLINE_SAID_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
  expect(result.current?.says).toBeUndefined();
  goes('online');
  expect(result.current?.says).toBeUndefined();
  pass(OFFLINE_SAID_EVERY_MS);
  goes('offline');
  pass(OFFLINE_SAID_AFTER_MS);
  expect(result.current?.says).toBe('nimbo.offline');
});

it('takes back its word that the connection is back when it goes again', () => {
  const { result } = renderHook(() => useOfflineShown());
  goes('offline');
  pass(OFFLINE_SAID_AFTER_MS);
  act(() => result.current?.onSaid?.());
  goes('online');
  expect(result.current?.says).toBe('nimbo.online');
  goes('offline');
  expect(result.current).toBeNull();
  pass(OFFLINE_AFTER_MS);
  expect(result.current).toMatchObject({ mood: 'sad' });
});
