// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { nimboEn } from '@/lib/i18n/dictionaries/nimbo';
import { nimboZhCN } from '@/lib/i18n/dictionaries/nimbo.zh-CN';
import {
  FRESH_MS,
  newsForNimbo,
  newsShown,
  tellNimbo,
} from '@/components/features/profile/nimboNews';
import { NIMBO_PROPS } from '../props';
import { seenStorageKey, type NimboSeen } from '../seen';
import { SETTLES_MS, useGoodNews } from './goodNews';

const hop = vi.hoisted(() => vi.fn());
vi.mock('../hop', () => ({ hop }));

const CHATGPT = { kind: 'plan', runtime: 'codex', account: 'ChatGPT' } as const;
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));
const tell = (news: Parameters<typeof tellNimbo>[0]) => act(() => tellNimbo(news));
const seen = (): NimboSeen => JSON.parse(localStorage.getItem(seenStorageKey('reader')) ?? '{}');
const onNewTask = () => renderHook(() => useGoodNews({ account: 'reader' }));

let hidden = false;
const show = (visible: boolean) => {
  hidden = !visible;
  act(() => void document.dispatchEvent(new Event('visibilitychange')));
};

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  newsShown();
  hop.mockClear();
  hidden = false;
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('tucks the first sign-in to a plan away and says so, once the page has settled', () => {
  const { result } = onNewTask();
  tell(CHATGPT);
  pass(SETTLES_MS - 1);
  expect(result.current).toBeNull();
  pass(1);
  expect(result.current).toMatchObject({
    id: 'news.plan.codex',
    mood: 'happy',
    wears: 'keepsake',
    says: 'nimbo.news.plan',
    values: { account: 'ChatGPT' },
  });
  // The dialog has said it already, so nobody is told against their wish.
  expect(result.current?.informs).toBeUndefined();
  expect(NIMBO_PROPS.keepsake).toBeDefined();
  expect(hop).toHaveBeenCalledTimes(1);
  // What was only shown has not been said.
  expect(seen().plans).toBeUndefined();
  act(() => result.current?.onSaid?.());
  expect(seen().plans).toEqual(['codex']);
});

it('is only glad of a renewed sign-in, and says it of another plan', () => {
  localStorage.setItem(seenStorageKey('reader'), JSON.stringify({ plans: ['codex'] }));
  const { result } = onNewTask();
  tell(CHATGPT);
  pass(SETTLES_MS);
  expect(result.current).toMatchObject({ mood: 'happy' });
  expect(result.current?.says).toBeUndefined();
  expect(result.current?.wears).toBeUndefined();
  expect(hop).not.toHaveBeenCalled();
  tell({ kind: 'plan', runtime: 'grok', account: 'Grok' });
  pass(SETTLES_MS);
  expect(result.current).toMatchObject({ says: 'nimbo.news.plan', values: { account: 'Grok' } });
  act(() => result.current?.onSaid?.());
  expect(seen().plans).toEqual(['codex', 'grok']);
});

it('hops without a word once GitHub is connected', () => {
  tellNimbo({ kind: 'github' });
  const { result } = onNewTask();
  pass(SETTLES_MS);
  expect(result.current).toMatchObject({ id: 'news.github', mood: 'happy' });
  expect(result.current?.says).toBeUndefined();
  expect(hop).toHaveBeenCalledTimes(1);
});

it('shows news from another page once, also where React mounts twice', () => {
  tellNimbo(CHATGPT);
  const first = renderHook(() => useGoodNews({ account: 'reader' }), { wrapper: StrictMode });
  pass(SETTLES_MS);
  expect(first.result.current).not.toBeNull();
  expect(hop).toHaveBeenCalledTimes(1);
  first.unmount();
  const again = onNewTask();
  pass(SETTLES_MS);
  expect(again.result.current).toBeNull();
});

it('keeps it for a reader who left the page before it could be shown', () => {
  tellNimbo(CHATGPT);
  const left = onNewTask();
  pass(SETTLES_MS / 2);
  left.unmount();
  const { result } = onNewTask();
  pass(SETTLES_MS);
  expect(result.current).not.toBeNull();
});

it('waits while the tab is hidden', () => {
  const { result } = onNewTask();
  show(false);
  tell(CHATGPT);
  pass(SETTLES_MS * 4);
  expect(result.current).toBeNull();
  show(true);
  pass(SETTLES_MS);
  expect(result.current).not.toBeNull();
});

it('drops news that is old, or another account’s', () => {
  tellNimbo({ kind: 'github' });
  vi.advanceTimersByTime(FRESH_MS.github);
  expect(newsForNimbo()).toBeNull();
  tellNimbo(CHATGPT);
  vi.advanceTimersByTime(FRESH_MS.github);
  expect(newsForNimbo()).toEqual(CHATGPT);
  clearAccountResources();
  expect(newsForNimbo()).toBeNull();
});

it('says nothing where nothing is kept, and tucks it away all the same', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('full');
  });
  const { result } = onNewTask();
  tell(CHATGPT);
  pass(SETTLES_MS);
  expect(result.current).toMatchObject({ wears: 'keepsake' });
  expect(result.current?.says).toBeUndefined();
});

it('has a line with room for the longest name of a plan', () => {
  for (const line of [nimboEn, nimboZhCN]) {
    expect(line['nimbo.news.plan'].replace('{account}', 'SuperGrok').length).toBeLessThanOrEqual(
      70,
    );
  }
});
