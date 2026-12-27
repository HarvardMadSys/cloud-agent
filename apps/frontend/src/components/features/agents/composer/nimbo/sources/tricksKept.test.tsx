// @vitest-environment jsdom
import { AppRouterContext } from 'next/dist/shared/lib/app-router-context.shared-runtime';
import type { ReactNode } from 'react';
import { act, cleanup, fireEvent, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { nimboEn } from '@/lib/i18n/dictionaries/nimbo';
import { nimboZhCN } from '@/lib/i18n/dictionaries/nimbo.zh-CN';
import { TRICKS } from '../found';
import { BAND } from '../reactions';
import { seenStorageKey, type NimboSeen } from '../seen';
import { TRICK_FOUND, type TrickFound } from '../useTricksKept';
import {
  TELLS_AFTER_MS,
  TELLS_WITHIN_MS,
  TRICKS_HREF,
  TRICKS_TO_TELL,
  useTricksTold,
} from './tricksKept';

const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const seen = (): NimboSeen => JSON.parse(localStorage.getItem(seenStorageKey('reader')) ?? '{}');
const finds = (trick: TrickFound['trick'], count: number) =>
  act(
    () => void document.dispatchEvent(new CustomEvent(TRICK_FOUND, { detail: { trick, count } })),
  );

const push = vi.fn();
const routed = ({ children }: { children: ReactNode }) => (
  <AppRouterContext.Provider value={{ push } as never}>{children}</AppRouterContext.Provider>
);
const told = (room: { account?: string } = { account: 'reader' }) =>
  renderHook(() => useTricksTold(room), { wrapper: routed });

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  push.mockClear();
});
afterEach(() => {
  cleanup();
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('says where the tricks are kept a moment after the third is found, and not before', () => {
  const { result } = told();
  finds('poke', 1);
  finds('spin', TRICKS_TO_TELL - 1);
  pass(TELLS_AFTER_MS + 100);
  expect(result.current).toBeNull();
  finds('fling', TRICKS_TO_TELL);
  pass(TELLS_AFTER_MS - 100);
  expect(result.current).toBeNull();
  pass(200);
  expect(result.current).toMatchObject({
    id: 'tricks.kept',
    mood: 'happy',
    says: 'nimbo.tricks.kept',
    priority: BAND.PLAY,
  });
  expect(result.current?.informs).toBeUndefined();
});

it('opens the list in Settings when its line is pressed', () => {
  const { result } = told();
  finds('fling', 3);
  pass(TELLS_AFTER_MS);
  result.current!.onPress!();
  expect(push).toHaveBeenCalledWith('/settings/my-settings#settings-nimbo');
  expect(TRICKS_HREF).toBe('/settings/my-settings#settings-nimbo');
});

it('waits for its turn behind another line, and is remembered when it is said, not before', () => {
  const first = told();
  finds('fling', 3);
  pass(TELLS_AFTER_MS);
  const waiting = first.result.current;
  expect(waiting?.says).toBe('nimbo.tricks.kept');
  // The same happening for as long as it waits: the engine says it when the silence ends.
  pass(TELLS_WITHIN_MS - 1_000);
  expect(first.result.current).toBe(waiting);
  expect(seen().tricks).toBeUndefined();
  // It found no turn: it tries again at the next trick.
  pass(2_000);
  expect(first.result.current).toBeNull();
  expect(seen().tricks).toBeUndefined();
  finds('tickle', 4);
  pass(TELLS_AFTER_MS);
  act(() => first.result.current!.onSaid!());
  expect(seen().tricks).toBe(true);
  // Said, it no longer waits, and a trick found later brings no second line.
  expect(first.result.current).toBeNull();
  finds('paste', 5);
  pass(TELLS_AFTER_MS);
  expect(first.result.current).toBeNull();
  first.unmount();
  const next = told();
  finds('dizzy', 6);
  pass(TELLS_AFTER_MS);
  expect(next.result.current).toBeNull();
});

it('keeps what else Nimbo remembers of the account', () => {
  localStorage.setItem(seenStorageKey('reader'), JSON.stringify({ hello: true, milestone: 10 }));
  const { result } = told();
  finds('fling', 3);
  pass(TELLS_AFTER_MS);
  act(() => result.current!.onSaid!());
  expect(seen()).toEqual({ hello: true, milestone: 10, tricks: true });
});

it('waits for the hand to leave Nimbo, since a poke sends a line away', () => {
  const nimbo = document.body.appendChild(document.createElement('button'));
  nimbo.className = 'ui-nimbo';
  const { result } = told();
  finds('poke', 3);
  pass(TELLS_AFTER_MS - 200);
  // The next poke: it starts to wait again when that is over.
  fireEvent.pointerDown(nimbo);
  pass(400);
  expect(result.current).toBeNull();
  fireEvent.pointerUp(nimbo);
  pass(TELLS_AFTER_MS - 200);
  expect(result.current).toBeNull();
  // A press elsewhere is no play with it.
  fireEvent.pointerDown(document.body);
  fireEvent.pointerUp(document.body);
  pass(200);
  expect(result.current?.says).toBe('nimbo.tricks.kept');
});

it('says nothing while it is in the hand, however long, and speaks once it is let go', () => {
  const nimbo = document.body.appendChild(document.createElement('button'));
  nimbo.className = 'ui-nimbo';
  const { result } = told();
  fireEvent.pointerDown(nimbo);
  finds('pickup', 3);
  pass(10 * TELLS_AFTER_MS);
  expect(result.current).toBeNull();
  // Let go outside it, where the pointer was dragged to.
  fireEvent.pointerUp(document.body);
  pass(TELLS_AFTER_MS - 100);
  expect(result.current).toBeNull();
  pass(100);
  expect(result.current?.says).toBe('nimbo.tricks.kept');
});

it('does not talk in its sleep', () => {
  const { result } = told();
  finds('asleep', 3);
  pass(TELLS_AFTER_MS);
  expect(result.current).toBeNull();
});

it('says nothing where the browser keeps nothing, or with no account', () => {
  const signedOut = told({});
  finds('fling', 3);
  pass(TELLS_AFTER_MS);
  expect(signedOut.result.current).toBeNull();
  signedOut.unmount();
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('The quota has been exceeded.', 'QuotaExceededError');
  });
  const { result } = told();
  finds('fling', 3);
  pass(TELLS_AFTER_MS);
  expect(result.current).toBeNull();
});

it('has its line and a short name for every trick, in both languages', () => {
  expect(nimboEn['nimbo.tricks.kept']).toBe('Ooh, you found another! I keep them all in Settings.');
  for (const words of [nimboEn, nimboZhCN]) {
    expect(words['nimbo.tricks.kept'].length).toBeLessThanOrEqual(70);
    expect(words['nimbo.tricks.kept']).not.toMatch(/the service|the server|Cloud Agent|服务/i);
  }
  for (const trick of TRICKS) {
    expect(nimboEn[`nimbo.trick.${trick}`].split(' ').length).toBeLessThanOrEqual(2);
    expect(nimboZhCN[`nimbo.trick.${trick}`].length).toBeLessThanOrEqual(4);
  }
});
