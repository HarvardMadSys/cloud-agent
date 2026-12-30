// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import type { AdminView } from './adminKept';
import { changeUnderWay } from './changeUnderWay';
import { useAdminRead } from './useAdminRead';

const onDenied = () => {};

/** A view whose answers the test gives, in the order they were asked; `kept` is from before. */
function answeredByHand(kept: string | null = null) {
  const asked: ReturnType<typeof deferred<string>>[] = [];
  const ask = () => {
    asked.push(deferred<string>());
    return asked[asked.length - 1].promise;
  };
  const view: AdminView<string> = {
    last: () => kept,
    read: vi.fn(ask),
    reread: vi.fn(ask),
    keep: vi.fn(),
  };
  return { asked, view };
}

it('loads a selection gone back to, and shows none of what it held before', async () => {
  const one = answeredByHand();
  const two = answeredByHand();
  const { result, rerender } = renderHook(({ view }) => useAdminRead(view, 0, onDenied), {
    initialProps: { view: one.view },
  });
  await act(async () => one.asked[0].resolve('old'));
  expect(result.current).toMatchObject({ data: 'old', loading: false });

  // Gone back before the other selection has answered.
  rerender({ view: two.view });
  expect(result.current).toMatchObject({ data: null, loading: true });
  rerender({ view: one.view });
  expect(result.current).toMatchObject({ data: null, loading: true, answered: false });

  await act(async () => one.asked[1].resolve('new'));
  expect(result.current).toMatchObject({ data: 'new', loading: false });
});

it('says that it is loading when a paused read goes on, and keeps its records but not its error', async () => {
  const { asked, view } = answeredByHand();
  const { result, rerender } = renderHook(
    ({ nonce, enabled }) => useAdminRead(view, nonce, onDenied, enabled),
    { initialProps: { nonce: 0, enabled: true } },
  );
  await act(async () => asked[0].resolve('records'));
  rerender({ nonce: 1, enabled: true });
  await act(async () => asked[1].reject(new Error('Out of reach')));
  expect(result.current).toMatchObject({ data: 'records', stale: true, loading: false });

  rerender({ nonce: 1, enabled: false });
  expect(result.current).toMatchObject({ data: 'records', loading: false });
  rerender({ nonce: 1, enabled: true });
  expect(result.current).toMatchObject({ data: 'records', error: null, loading: true });

  await act(async () => asked[2].reject(new Error('Out of reach')));
  expect(result.current).toMatchObject({ data: 'records', stale: true, loading: false });
});

it('shows the answer kept from before while it reads, and keeps it when that read fails', async () => {
  const { asked, view } = answeredByHand('kept');
  const { result } = renderHook(() => useAdminRead(view, 0, onDenied));
  expect(result.current).toMatchObject({ data: 'kept', loading: true, stale: false, error: null });
  await act(async () => asked[0].reject(new Error('Out of reach')));
  expect(result.current).toMatchObject({ data: 'kept', loading: false, stale: true });
  expect(result.current.error).toBe('Out of reach');
});

it('shows what a read answered after it was left, once it goes on', async () => {
  const { asked, view } = answeredByHand();
  const { result, rerender } = renderHook(
    ({ enabled }) => useAdminRead(view, 0, onDenied, enabled),
    {
      initialProps: { enabled: true },
    },
  );
  rerender({ enabled: false });
  await act(async () => asked[0].resolve('answered meanwhile'));
  expect(result.current.data).toBeNull();
  view.last = () => 'answered meanwhile';
  rerender({ enabled: true });
  expect(result.current).toMatchObject({ data: 'answered meanwhile', loading: true });
});

it('shows nothing kept from before once the read is refused', async () => {
  const { asked, view } = answeredByHand('kept');
  const denied = vi.fn();
  const { result } = renderHook(() => useAdminRead(view, 0, denied));
  await act(async () => asked[0].reject(new APIError('FORBIDDEN', 'Denied', 403)));
  expect(denied).toHaveBeenCalledTimes(1);
  expect(result.current).toMatchObject({ data: null, error: null });
});

it('drops a read under way on Refresh, and joins one when it opens', async () => {
  const { view } = answeredByHand();
  const { rerender } = renderHook(({ nonce }) => useAdminRead(view, nonce, onDenied), {
    initialProps: { nonce: 0 },
  });
  expect([view.read, view.reread].map((read) => vi.mocked(read).mock.calls.length)).toEqual([1, 0]);
  rerender({ nonce: 1 });
  expect([view.read, view.reread].map((read) => vi.mocked(read).mock.calls.length)).toEqual([1, 1]);
});

it('takes an answer that came with a change, and keeps it for the next visit', async () => {
  const { asked, view } = answeredByHand();
  const { result } = renderHook(() => useAdminRead(view, 0, onDenied));
  await act(async () => asked[0].resolve('before'));
  act(() => result.current.replace('after'));
  expect(result.current).toMatchObject({ data: 'after', loading: false });
  expect(view.keep).toHaveBeenCalledExactlyOnceWith('after');
});

it('reads again behind its answer once a change under way when it opened has ended', async () => {
  const end = changeUnderWay();
  const { asked, view } = answeredByHand();
  const { result } = renderHook(() => useAdminRead(view, 0, onDenied));
  await act(async () => asked[0].resolve('from before the change'));
  expect(asked).toHaveLength(1);
  await act(async () => end());
  expect(asked).toHaveLength(2);
  expect(result.current).toMatchObject({ data: 'from before the change', loading: false });
  await act(async () => asked[1].resolve('after'));
  expect(result.current.data).toBe('after');
});
it('reads the same view again on a retry, and only that', async () => {
  const { asked, view } = answeredByHand();
  const { result } = renderHook(() => useAdminRead(view, 0, onDenied));
  await act(async () => asked[0].reject(new Error('Out of reach')));
  expect(result.current).toMatchObject({ data: null, error: 'Out of reach' });

  act(() => result.current.retry());
  expect(view.reread).toHaveBeenCalledTimes(1);
  expect(result.current).toMatchObject({ error: null, loading: true });
  await act(async () => asked[1].resolve('records'));
  expect(result.current).toMatchObject({ data: 'records', error: null, loading: false });
});
