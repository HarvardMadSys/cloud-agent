// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { SERVICE_LOAD_EVERY_MS, SERVICE_LOAD_READ_MS, useServiceLoad } from './useServiceLoad';

const getServiceLoad = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/serviceLoad', () => ({ getServiceLoad }));

let hidden = false;
function show(shown: boolean) {
  hidden = !shown;
  act(() => void document.dispatchEvent(new Event('visibilitychange')));
}
/** Lets the time pass, and the reads that fall due in it answer. */
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
/** The query hands an answer to its views a timer after it has it. */
const shown = () => pass(1);

beforeEach(() => {
  hidden = false;
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
  getServiceLoad.mockReset().mockResolvedValue('busy');
});
afterEach(() => {
  cleanup();
  appQueryClient.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('is normal until the first answer, then the level the service gives', async () => {
  let answer = (_level: string) => {};
  getServiceLoad.mockReturnValue(new Promise((resolve) => (answer = resolve)));
  const { result } = renderHook(() => useServiceLoad());

  expect(result.current).toBe('normal');
  await act(async () => answer('full'));
  await waitFor(() => expect(result.current).toBe('full'));
  expect(getServiceLoad).toHaveBeenCalledTimes(1);
});

it('reads again every minute while the page is shown', async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useServiceLoad());
  await pass(0);
  expect(result.current).toBe('busy');

  getServiceLoad.mockResolvedValue('normal');
  await pass(SERVICE_LOAD_EVERY_MS - 1);
  expect(getServiceLoad).toHaveBeenCalledTimes(1);
  await pass(1);
  expect(getServiceLoad).toHaveBeenCalledTimes(2);
  await shown();
  expect(result.current).toBe('normal');
  await pass(SERVICE_LOAD_EVERY_MS);
  expect(getServiceLoad).toHaveBeenCalledTimes(3);
});

it('stops while the page is hidden and reads when it returns', async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useServiceLoad());
  await pass(0);

  show(false);
  await pass(10 * SERVICE_LOAD_EVERY_MS);
  expect(getServiceLoad).toHaveBeenCalledTimes(1);

  getServiceLoad.mockResolvedValue('full');
  show(true);
  await shown();
  expect(getServiceLoad).toHaveBeenCalledTimes(2);
  expect(result.current).toBe('full');
});

it('is normal after a read that failed, and the level again once one answers', async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useServiceLoad());
  await pass(0);
  expect(result.current).toBe('busy');

  getServiceLoad.mockRejectedValue(new Error('503'));
  await pass(SERVICE_LOAD_EVERY_MS);
  await shown();
  expect(result.current).toBe('normal');

  getServiceLoad.mockResolvedValue('full');
  await pass(SERVICE_LOAD_EVERY_MS);
  await shown();
  expect(result.current).toBe('full');
});

it('is normal when the first read fails', async () => {
  getServiceLoad.mockRejectedValue(new Error('offline'));
  const { result } = renderHook(() => useServiceLoad());
  await waitFor(() => expect(getServiceLoad).toHaveBeenCalled());
  expect(result.current).toBe('normal');
});

it('takes a level it does not know as normal', async () => {
  getServiceLoad.mockResolvedValue('melting');
  const { result } = renderHook(() => useServiceLoad());
  await waitFor(() => expect(getServiceLoad).toHaveBeenCalled());
  await act(async () => {});
  expect(result.current).toBe('normal');
});

it('sends nothing and is normal while it is not enabled', async () => {
  vi.useFakeTimers();
  const { result, rerender } = renderHook(({ on }) => useServiceLoad(on), {
    initialProps: { on: false },
  });
  await pass(3 * SERVICE_LOAD_EVERY_MS);
  expect(getServiceLoad).not.toHaveBeenCalled();
  expect(result.current).toBe('normal');

  rerender({ on: true });
  await shown();
  expect(result.current).toBe('busy');
  rerender({ on: false });
  expect(result.current).toBe('normal');
});

it('gives up a read that hangs, and is normal until one answers', async () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useServiceLoad());
  await shown();
  expect(result.current).toBe('busy');

  getServiceLoad.mockImplementation(
    (signal: AbortSignal) =>
      new Promise((_resolve, reject) =>
        signal.addEventListener('abort', () => reject(new Error('aborted'))),
      ),
  );
  await pass(SERVICE_LOAD_EVERY_MS + SERVICE_LOAD_READ_MS - 1);
  expect(result.current).toBe('busy');
  await pass(1);
  await shown();
  expect(result.current).toBe('normal');

  getServiceLoad.mockReset().mockResolvedValue('full');
  await pass(SERVICE_LOAD_EVERY_MS);
  await shown();
  expect(result.current).toBe('full');
});

it('two views shown together send one read a minute', async () => {
  vi.useFakeTimers();
  renderHook(() => useServiceLoad());
  await pass(SERVICE_LOAD_EVERY_MS / 4);
  const later = renderHook(() => useServiceLoad());
  expect(getServiceLoad).toHaveBeenCalledTimes(1);

  await pass(3 * SERVICE_LOAD_EVERY_MS);
  expect(getServiceLoad).toHaveBeenCalledTimes(4);
  expect(later.result.current).toBe('busy');
});

it('two views that show it share one read', async () => {
  const first = renderHook(() => useServiceLoad());
  const second = renderHook(() => useServiceLoad());
  await waitFor(() => expect(second.result.current).toBe('busy'));
  expect(first.result.current).toBe('busy');
  expect(getServiceLoad).toHaveBeenCalledTimes(1);
});
