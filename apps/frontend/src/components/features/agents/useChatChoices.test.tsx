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

it('reads again before each change, and reads nothing during one', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  const now = deferred<string[]>();
  load.mockReturnValueOnce(now.promise);
  const sent = deferred<string[]>();
  const send = vi.fn(() => sent.promise);
  act(() => void result.current.change(send));
  // The list stays while it is read: only its switches are held.
  expect(result.current).toMatchObject({ data: ['gpu'], loading: false, saving: true });
  act(() => result.current.reload());
  expect(load).toHaveBeenCalledTimes(2);
  expect(send).not.toHaveBeenCalled();
  await act(async () => now.resolve(['gpu', 'lab']));
  expect(send).toHaveBeenCalledExactlyOnceWith('chat', ['gpu', 'lab']);
  await act(async () => sent.resolve(['lab']));
  expect(result.current).toMatchObject({ data: ['lab'], loading: false, saving: false });
  expect(load).toHaveBeenCalledTimes(2);
});

it('lets go of a read under way for the one before a change', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  const read = deferred<string[]>();
  load.mockReturnValueOnce(read.promise);
  act(() => result.current.reload());
  load.mockResolvedValueOnce(['gpu', 'lab']);
  const sent = deferred<string[]>();
  const send = vi.fn(() => sent.promise);
  await act(async () => void result.current.change(send));
  expect(send).toHaveBeenCalledExactlyOnceWith('chat', ['gpu', 'lab']);
  await act(async () => read.resolve(['old']));
  expect(result.current).toMatchObject({ data: ['gpu', 'lab'], saving: true });
  await act(async () => sent.resolve(['lab']));
  expect(result.current).toMatchObject({ data: ['lab'], loading: false, saving: false });
});

it('changes nothing until it could be read again, and says why', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  const send = vi.fn(async () => ['db']);
  const onError = vi.fn();
  load.mockRejectedValueOnce(new Error('not read'));
  await act(() => result.current.change(send, onError));
  expect(send).not.toHaveBeenCalled();
  expect(result.current).toMatchObject({ data: ['gpu'], error: 'not read', saving: false });
  expect(onError.mock.calls).toEqual([[null], ['not read']]);

  load.mockResolvedValueOnce(['lab']);
  await act(() => result.current.change(send, onError));
  expect(send).toHaveBeenCalledExactlyOnceWith('chat', ['lab']);
  expect(result.current).toMatchObject({ data: ['db'], error: null });
  expect(onError.mock.calls.slice(2)).toEqual([[null]]);
});

it('keeps what it has when a change is refused, and says so until the next answer', async () => {
  load.mockResolvedValue(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  const onError = vi.fn();
  await act(() => result.current.change(() => Promise.reject(new Error('not saved')), onError));
  expect(result.current).toMatchObject({ data: ['gpu'], error: 'not saved', saving: false });
  expect(onError.mock.calls).toEqual([[null], ['not saved']]);

  load.mockResolvedValueOnce(['db']);
  act(() => result.current.reload());
  expect(result.current).toMatchObject({ error: null, loading: true });
  await waitFor(() => expect(result.current).toMatchObject({ data: ['db'], error: null }));
});
