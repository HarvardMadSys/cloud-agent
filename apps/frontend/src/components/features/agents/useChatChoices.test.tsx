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

it('changes what a new read says while one is under way, and reads nothing during a change', async () => {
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
  expect(result.current).toMatchObject({ loading: false, saving: true });
  const reads = load.mock.calls.length;
  act(() => result.current.reload());
  expect(load).toHaveBeenCalledTimes(reads);
  await act(async () => read.resolve(['old']));
  expect(result.current).toMatchObject({ data: ['gpu', 'lab'], saving: true });
  await act(async () => sent.resolve(['lab']));
  expect(result.current).toMatchObject({ data: ['lab'], loading: false, saving: false });
});

it('changes nothing after a failed read until it could be read again', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  load.mockRejectedValueOnce(new Error('not read'));
  await act(async () => result.current.reload());
  expect(result.current).toMatchObject({ data: ['gpu'], error: 'not read' });

  const send = vi.fn(async () => ['db']);
  load.mockRejectedValueOnce(new Error('still not read'));
  await act(() => result.current.change(send));
  expect(send).not.toHaveBeenCalled();
  expect(result.current).toMatchObject({ data: ['gpu'], error: 'still not read', saving: false });

  load.mockResolvedValueOnce(['lab']);
  await act(() => result.current.change(send));
  expect(send).toHaveBeenCalledExactlyOnceWith('chat', ['lab']);
  expect(result.current).toMatchObject({ data: ['db'], error: null });
});

it('keeps what it has when a change fails, and says so until the next answer', async () => {
  load.mockResolvedValueOnce(['gpu']);
  const { result } = open();
  await waitFor(() => expect(result.current.data).toEqual(['gpu']));
  await act(() => result.current.change(() => Promise.reject(new Error('not saved'))));
  expect(result.current).toMatchObject({ data: ['gpu'], error: 'not saved', saving: false });

  load.mockResolvedValueOnce(['db']);
  act(() => result.current.reload());
  expect(result.current).toMatchObject({ error: null, loading: true });
  await waitFor(() => expect(result.current).toMatchObject({ data: ['db'], error: null }));
});
