// @vitest-environment jsdom
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { cancelAgentJob } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { APIError } from '@/lib/utils/errors';
import type { AgentJob } from '../types';
import { useSideChatSend } from './useSideChatSend';

vi.mock('@/lib/api/pendingMessages', () => ({ submitThreadMessage: vi.fn() }));
const toast = vi.hoisted(() => vi.fn());
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('@/lib/api/agents', () => ({ cancelAgentJob: vi.fn() }));

afterEach(() => vi.resetAllMocks());

type Options = Parameters<typeof useSideChatSend>[0];

/** The options a ready side chat with a held message passes, but for `overrides`. */
function options(overrides: Partial<Options>): Options {
  return {
    ready: true,
    status: 'ready',
    current: { id: 'side-copy', threadId: 'side' } as AgentJob,
    session: { threadId: 'side' },
    unavailable: false,
    modelUnavailable: false,
    running: false,
    canFixReview: false,
    draft: 'Held message',
    setDraft: vi.fn(),
    model: {} as Options['model'],
    effort: '',
    attachments: {
      ids: [],
      uploading: false,
      reset: vi.fn(),
      whileSending: <T,>(promise: Promise<T>) => promise,
    } as unknown as Options['attachments'],
    queue: { apply: vi.fn() } as unknown as Options['queue'],
    advance: vi.fn(() => true),
    reload: vi.fn(),
    scroll: { followLatest: vi.fn() },
    submission: { current: false },
    stopRequested: { current: false },
    mounted: { current: true },
    setSubmitting: vi.fn(),
    setStopping: vi.fn(),
    setActionError: vi.fn(),
    sendWhenReady: true,
    setSendWhenReady: vi.fn(),
    ...overrides,
  };
}

describe('a message held until the side chat is ready', () => {
  it.each([
    ['an image is still uploading', { uploading: true, modelUnavailable: false }],
    ['the model cannot be used yet', { uploading: false, modelUnavailable: true }],
  ])('keeps waiting while %s, and goes once it can', async (_, blocked) => {
    vi.mocked(submitThreadMessage).mockReturnValue(new Promise(() => {}));
    const held = options({});
    const waiting: Options = {
      ...held,
      modelUnavailable: blocked.modelUnavailable,
      attachments: { ...held.attachments, uploading: blocked.uploading },
    };
    const view = renderHook((props: Options) => useSideChatSend(props), {
      initialProps: waiting,
    });
    expect(held.setSendWhenReady).not.toHaveBeenCalled();
    expect(submitThreadMessage).not.toHaveBeenCalled();

    await act(async () => view.rerender(held));
    expect(held.setSendWhenReady).toHaveBeenCalledWith(false);
    expect(submitThreadMessage).toHaveBeenCalledTimes(1);
    expect(vi.mocked(submitThreadMessage).mock.calls[0]![1]).toMatchObject({
      prompt: 'Held message',
    });
  });
});

it('says that the turn had ended before its Stop arrived, and reads the side chat again', async () => {
  vi.mocked(cancelAgentJob).mockResolvedValue({
    id: 'side-copy',
    state: 'succeeded',
    cancel_requested: false,
  });
  const props = options({ running: true, sendWhenReady: false });
  const { result } = renderHook(() => useSideChatSend(props));
  await act(() => result.current.stop());
  expect(toast).toHaveBeenCalledWith('This run had already ended. Nothing was stopped.');
  expect(props.reload).toHaveBeenCalledOnce();
});

it('says that a message had already arrived on other choices, and keeps the draft', async () => {
  const made = { pending: { model: 'large', reasoning_effort: 'auto' }, job: null };
  vi.mocked(submitThreadMessage).mockRejectedValue(
    new APIError('message_already_arrived', 'Arrived', 409, { made }),
  );
  const props = options({});
  renderHook(() => useSideChatSend(props));
  await waitFor(() =>
    expect(props.setActionError).toHaveBeenLastCalledWith(
      expect.stringContaining('had already arrived and runs on large.'),
    ),
  );
  expect(props.setDraft).not.toHaveBeenCalled();
  expect(props.reload).toHaveBeenCalled();
});
