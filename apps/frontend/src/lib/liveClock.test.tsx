// @vitest-environment jsdom
import { act, cleanup, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { setPageHidden } from '@/test/pageVisibility';

import { useLiveClock } from './liveClock';
import { useNow } from './useNow';

const START = Date.parse('2026-01-01T00:00:00Z');

beforeEach(() => {
  vi.useFakeTimers({ now: START });
  setPageHidden(false);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
const seconds = () => screen.getAllByRole('listitem').map((row) => row.textContent);

function Row() {
  return <li>{Math.floor((useNow(true) - START) / 1000)}</li>;
}

it('changes every running time at the same moment, whenever each was opened', async () => {
  const view = render(<Row key="one" />);
  await pass(400);
  view.rerender([<Row key="one" />, <Row key="two" />]);
  await pass(599);
  expect(seconds()).toEqual(['0', '0']);
  await pass(1);
  expect(seconds()).toEqual(['1', '1']);
  expect(vi.getTimerCount()).toBe(1);
});

it('does not tick while the page is hidden, and is right as soon as it is shown', async () => {
  const drawn = vi.fn();
  const { unmount } = renderHook(() => drawn(useNow(true) - START));
  const before = drawn.mock.calls.length;
  act(() => setPageHidden(true));
  expect(vi.getTimerCount()).toBe(0);
  await pass(90_000);
  expect(drawn).toHaveBeenCalledTimes(before);
  act(() => setPageHidden(false));
  expect(drawn).toHaveBeenLastCalledWith(90_000);
  await pass(1_000);
  expect(drawn).toHaveBeenLastCalledWith(91_000);
  unmount();
  expect(vi.getTimerCount()).toBe(0);
});

it('redraws a part only when what it selects changes', async () => {
  const from = performance.now();
  const drawn = vi.fn();
  renderHook(() => drawn(useLiveClock((now) => Math.floor((now - from) / 10_000))));
  const before = drawn.mock.calls.length;
  await pass(9_000);
  expect(drawn).toHaveBeenCalledTimes(before);
  await pass(1_000);
  expect(drawn).toHaveBeenCalledTimes(before + 1);
  expect(drawn).toHaveBeenLastCalledWith(1);
});

it('draws the right time first when it is read again after a pause', async () => {
  const drawn = vi.fn();
  const errors = vi.spyOn(console, 'error');
  const open = () =>
    renderHook(() => {
      drawn(useLiveClock(), performance.now());
    });
  open().unmount();
  await pass(90_000);
  drawn.mockClear();
  open();
  const [shown, now] = drawn.mock.calls[0];
  expect(shown).toBe(now);
  expect(errors).not.toHaveBeenCalled();
});
