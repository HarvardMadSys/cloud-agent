// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cancelAgentJob, forkAgentJob } from '@/lib/api/agents';
import { deferred } from '@/test/deferred';
import { stopAnswer } from '@/test/stopAnswer';
import { APIError } from '@/lib/utils/errors';
import { composerDraftStorageKey } from '../composer/useComposerDraft';
import type { AgentJob } from '../types';
import { useJobRunActions } from './useJobRunActions';
// Loaded on first use: here before the first test, so that no wait includes it.
import '../fork/forkRefused';
import '../fork/lostFork';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => navigation }));
vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
const toasts = vi.hoisted(() =>
  Object.assign(vi.fn(), {
    loading: vi.fn(() => 'progress'),
    success: vi.fn(),
    error: vi.fn(),
    dismiss: vi.fn(),
  }),
);
vi.mock('react-hot-toast', () => ({ default: toasts }));
vi.mock('@/lib/api/agents', () => ({
  forkAgentJob: vi.fn(),
  cancelAgentJob: vi.fn(),
  restoreAgentJob: vi.fn(),
}));

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('fork completion and page lifetime', () => {
  it.each([false, true])('respects a user leaving while Fork is pending: %s', async (leave) => {
    const held = deferred<Awaited<ReturnType<typeof forkAgentJob>>>();
    vi.mocked(forkAgentJob).mockReturnValue(held.promise);
    const job = {
      id: 'source-turn',
      threadId: 'source-chat',
      state: 'done',
      workspaceShared: true,
      sandboxId: 'sandbox',
      nativeForkAvailable: true,
    } as AgentJob;
    const { result, unmount } = renderHook(() =>
      useJobRunActions({ job, userId: 'owner', onError: vi.fn() }),
    );
    act(() => result.current.forkFrom(job.id));
    expect(forkAgentJob).not.toHaveBeenCalled();
    act(() => result.current.forkDialog?.confirm('then'));
    expect(forkAgentJob).toHaveBeenCalledWith(job.id, { workspace: 'own', rewind: false });
    if (leave) unmount();
    await act(async () => {
      held.resolve({ id: 'fork-result', thread_id: 'fork-chat' } as Awaited<
        ReturnType<typeof forkAgentJob>
      >);
    });
    await vi.waitFor(() =>
      expect(toasts.success).toHaveBeenCalledWith(expect.any(Function), {
        id: 'progress',
        duration: 8000,
      }),
    );
    if (leave) expect(navigation.push).not.toHaveBeenCalled();
    else expect(navigation.push).toHaveBeenCalledWith('/fork-result');
  });

  it('asks again when the answer was lost, and then keeps the message of an Edit & rewind', async () => {
    vi.mocked(forkAgentJob)
      .mockRejectedValueOnce(new APIError('TIMEOUT_ERROR', 'HTTP 524: ', 524))
      .mockResolvedValueOnce({ id: 'fork-result', thread_id: 'fork-chat' } as Awaited<
        ReturnType<typeof forkAgentJob>
      >);
    const job = { id: 'source-turn', threadId: 'source-chat', state: 'done' } as AgentJob;
    const onError = vi.fn();
    const { result } = renderHook(() => useJobRunActions({ job, userId: 'owner', onError }));
    act(() => result.current.forkFrom(job.id, 'the message'));
    act(() => result.current.forkDialog?.confirm('then'));

    await vi.waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/fork-result'), 5_000);
    expect(forkAgentJob).toHaveBeenCalledTimes(2);
    expect(onError).not.toHaveBeenCalledWith(expect.any(String));
    expect(localStorage.getItem(composerDraftStorageKey('owner', 'fork-chat'))).toContain(
      'the message',
    );
  });

  it.each(['leave', 'switch chat', 'switch account'] as const)(
    'ignores a late failure after the user chooses to %s',
    async (action) => {
      let fail!: (cause: Error) => void;
      vi.mocked(forkAgentJob).mockReturnValue(new Promise((_resolve, reject) => (fail = reject)));
      const job = {
        id: 'source-turn',
        threadId: 'source-chat',
        state: 'done',
        workspaceShared: true,
        sandboxId: 'sandbox',
        nativeForkAvailable: true,
      } as AgentJob;
      const onError = vi.fn();
      const { result, rerender, unmount } = renderHook(
        (props) => useJobRunActions({ ...props, onError }),
        { initialProps: { job, userId: 'owner' } },
      );
      act(() => result.current.forkFrom(job.id));
      act(() => result.current.forkDialog?.confirm('then'));
      if (action === 'leave') unmount();
      else if (action === 'switch chat') {
        rerender({ job: { ...job, id: 'other-turn', threadId: 'other-chat' }, userId: 'owner' });
      } else rerender({ job, userId: 'other-owner' });
      onError.mockClear();
      await act(async () => {
        fail(new Error('Late Fork failure'));
      });
      await vi.waitFor(() =>
        expect(toasts.error).toHaveBeenCalledWith('Late Fork failure', { id: 'progress' }),
      );
      expect(onError).not.toHaveBeenCalled();
      expect(navigation.push).not.toHaveBeenCalled();
    },
  );
});

describe('a Stop', () => {
  const job = { id: 'turn', state: 'running' } as AgentJob;

  it.each([
    ['still running', stopAnswer('turn'), 0],
    ['cancelled before a host took it', { ...stopAnswer('turn'), state: 'cancelled' }, 0],
    ['ended already', { id: 'turn', state: 'succeeded', cancel_requested: false }, 1],
  ])('of a turn that was %s', async (_, answer, times) => {
    vi.mocked(cancelAgentJob).mockResolvedValue(answer);
    const onReload = vi.fn();
    const { result } = renderHook(() => useJobRunActions({ job, onReload, onError: vi.fn() }));
    await act(() => result.current.stop());
    expect(toasts).toHaveBeenCalledTimes(times);
    if (times) expect(toasts).toHaveBeenCalledWith('conversationPage.stopTooLate');
    expect(onReload).toHaveBeenCalledOnce();
    expect(cancelAgentJob).toHaveBeenCalledOnce();
  });
});
