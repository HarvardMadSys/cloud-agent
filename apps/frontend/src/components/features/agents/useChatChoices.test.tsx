// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { keptRead } from '@/lib/query/keptRead';
import { deferred } from '@/test/deferred';
import { useChatChoices } from './useChatChoices';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'alice' }));

const load = vi.fn<(threadId: string) => Promise<string[]>>();
const servers = keptRead('test-choices', (_signal, threadId: string) => load(threadId), {
  most: 0,
});
const open = (atOnce = true) =>
  renderHook(({ at }) => useChatChoices(servers, 'chat', { atOnce: at }), {
    initialProps: { at: atOnce },
  });

beforeEach(() => void load.mockReset());
afterEach(cleanup);

it('reads once it may, or when it is asked to', async () => {
  load.mockResolvedValue(['gpu']);
  const { result, rerender } = open(false);
  expect(load).not.toHaveBeenCalled();
  expect(result.current).toMatchObject({ data: null, loading: false });
  rerender({ at: true });
  expect(result.current.loading).toBe(true);
  await waitFor(() => expect(result.current).toMatchObject({ data: ['gpu'], loading: false }));

  cleanup();
  const asked = open(false);
  act(() => asked.result.current.reload());
  expect(asked.result.current.loading).toBe(true);
  await waitFor(() => expect(asked.result.current.data).toEqual(['gpu']));
  expect(load).toHaveBeenCalledTimes(2);
});

it('shows nothing of an earlier visit', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const before = open();
  await waitFor(() => expect(before.result.current.data).toEqual(['gpu']));
  await act(() => before.result.current.change(async () => ['lab']));
  before.unmount();
  load.mockReturnValueOnce(deferred<string[]>().promise);
  expect(open().result.current).toMatchObject({ data: null, loading: true });
});

it('lets go of a read sent before a change, and reads nothing while one is out', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  const read = deferred<string[]>();
  load.mockReturnValue(read.promise);
  act(() => result.current.reload());
  const sent = deferred<string[]>();
  act(() => void result.current.change(() => sent.promise));
  expect(result.current).toMatchObject({ loading: false, saving: true });
  const reads = load.mock.calls.length;
  act(() => result.current.reload());
  expect(load).toHaveBeenCalledTimes(reads);
  await act(async () => read.resolve(['old']));
  expect(result.current).toMatchObject({ data: ['gpu'], saving: true });
  await act(async () => sent.resolve(['lab']));
  expect(result.current).toMatchObject({ data: ['lab'], loading: false, saving: false });
});

it('keeps what it has when a read or a change fails, until the next answer', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  load.mockRejectedValueOnce(new Error('not read'));
  act(() => result.current.reload());
  await waitFor(() => expect(result.current.error).toBe('not read'));
  expect(result.current.data).toEqual(['gpu']);

  await act(() => result.current.change(async () => ['lab']));
  expect(result.current).toMatchObject({ data: ['lab'], error: null });
  await act(() => result.current.change(() => Promise.reject(new Error('not saved'))));
  expect(result.current).toMatchObject({ data: ['lab'], error: 'not saved', saving: false });

  load.mockResolvedValueOnce(['db']);
  act(() => result.current.reload());
  expect(result.current).toMatchObject({ error: null, loading: true });
  await waitFor(() => expect(result.current).toMatchObject({ data: ['db'], error: null }));
});
