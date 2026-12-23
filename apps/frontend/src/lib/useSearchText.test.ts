// @vitest-environment jsdom

import { act, cleanup, renderHook } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { COMPOSING_SETTLE_MS, SEARCH_SETTLE_MS, useSearchText } from './useSearchText';

const searched = vi.fn();

beforeEach(() => {
  vi.useFakeTimers();
  searched.mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** A box over words kept beside it, which something else can change too. */
function box(first = '') {
  const { result } = renderHook(() => {
    const [words, setWords] = useState(first);
    const [text, type, searchNow] = useSearchText(words, (next) => {
      searched(next);
      setWords(next);
    });
    return { words, setWords, text, type, searchNow };
  });
  return {
    shown: () => result.current.text,
    type: (text: string, composing?: boolean) => act(() => result.current.type(text, composing)),
    searchNow: () => act(() => result.current.searchNow()),
    arrive: (words: string) => act(() => result.current.setWords(words)),
  };
}
const wait = (ms = SEARCH_SETTLE_MS) => act(() => void vi.advanceTimersByTime(ms));

it('searches once when typing pauses', () => {
  const search = box();
  search.type('lo');
  wait(SEARCH_SETTLE_MS - 1);
  search.type('login');
  wait(SEARCH_SETTLE_MS - 1);
  expect(searched).not.toHaveBeenCalled();
  wait(1);
  expect(searched.mock.calls).toEqual([['login']]);
});

it('does not search again for a space around the same words, and keeps it in the box', () => {
  const search = box();
  search.type('login');
  wait();
  search.type('login ');
  wait();
  expect(searched.mock.calls).toEqual([['login']]);
  expect(search.shown()).toBe('login ');
});

it('ends the search as soon as the box is emptied, a search still waiting included', () => {
  const search = box('login');
  search.type('login page');
  search.type('');
  expect(searched.mock.calls).toEqual([['']]);
  wait();
  expect(searched).toHaveBeenCalledTimes(1);
});

it('shows words that change another way, over a search still waiting', () => {
  const search = box('login');
  search.type('login page');
  search.arrive('');
  expect(search.shown()).toBe('');
  search.arrive('login');
  expect(search.shown()).toBe('login');
  wait();
  expect(searched).not.toHaveBeenCalled();
});

it('keeps a key pressed while its own words are on their way', () => {
  const { result, rerender } = renderHook(({ words }) => useSearchText(words, searched), {
    initialProps: { words: '' },
  });
  act(() => result.current[1]('lo'));
  wait();
  act(() => result.current[1]('log'));
  rerender({ words: 'lo' });
  expect(result.current[0]).toBe('log');
  wait();
  expect(searched).toHaveBeenLastCalledWith('log');
});

it.each([['a', ''], [' ']])('sends nothing for %j typed over no search', (...typed) => {
  const search = box();
  for (const text of typed) search.type(text);
  wait();
  expect(searched).not.toHaveBeenCalled();
});

it('searches now when asked, once, and leaves the box as it is', () => {
  const search = box();
  search.type('login ');
  search.searchNow();
  expect(searched.mock.calls).toEqual([['login']]);
  expect(search.shown()).toBe('login ');
  search.searchNow();
  wait();
  expect(searched).toHaveBeenCalledTimes(1);
});

it('waits longer for words an input method is still composing', () => {
  const search = box();
  search.type('ni', true);
  search.searchNow();
  wait(COMPOSING_SETTLE_MS - 1);
  search.type('你好', true);
  wait(COMPOSING_SETTLE_MS - 1);
  expect(searched).not.toHaveBeenCalled();
  search.type('你好', false);
  wait();
  expect(searched.mock.calls).toEqual([['你好']]);
});

it('searches for words whose composition does not end', () => {
  const search = box();
  search.type('검색', true);
  wait(COMPOSING_SETTLE_MS);
  expect(searched.mock.calls).toEqual([['검색']]);
});
