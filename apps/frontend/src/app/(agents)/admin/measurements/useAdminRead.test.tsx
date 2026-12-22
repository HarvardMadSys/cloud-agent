// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

import { deferred } from '@/test/deferred';
import { useAdminRead } from './useAdminRead';

const onDenied = () => {};

/** A read whose answers the test gives, in the order it was asked. */
function answeredByHand() {
  const asked: ReturnType<typeof deferred<string>>[] = [];
  const read = vi.fn(() => {
    asked.push(deferred<string>());
    return asked[asked.length - 1].promise;
  });
  return { asked, read };
}

it('loads a selection gone back to, and shows none of what it held before', async () => {
  const one = answeredByHand();
  const two = answeredByHand();
  const { result, rerender } = renderHook(({ read }) => useAdminRead(read, 0, onDenied), {
    initialProps: { read: one.read },
  });
  await act(async () => one.asked[0].resolve('old'));
  expect(result.current).toMatchObject({ data: 'old', loading: false });

  // Gone back before the other selection has answered.
  rerender({ read: two.read });
  expect(result.current).toMatchObject({ data: null, loading: true });
  rerender({ read: one.read });
  expect(result.current).toMatchObject({ data: null, loading: true, answered: false });

  await act(async () => one.asked[1].resolve('new'));
  expect(result.current).toMatchObject({ data: 'new', loading: false });
});

it('says that it is loading when a paused read goes on, and keeps its records but not its error', async () => {
  const { asked, read } = answeredByHand();
  const { result, rerender } = renderHook(
    ({ nonce, enabled }) => useAdminRead(read, nonce, onDenied, enabled),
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
