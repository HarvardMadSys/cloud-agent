// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import {
  submitThreadMessage,
  type PendingMessageApi,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';
import { APIError } from '@/lib/utils/errors';
import { RUNNING_JOB } from '@/test/agentJobs';
import { agentConfig } from '@/test/connectionConfig';

import { toDisplayJob } from '../adapt/jobAdapter';
import type { PendingQueue } from '../composer/usePendingMessages';
import type { AgentJob } from '../types';
import { signInResendRequestId, useSignInAgain } from './useSignInAgain';

// The one-click sign-in on a turn that failed because the chat's agent was not
// signed in to its owner's own subscription: what the failed turn's card
// offers, and the message it sends again once the login succeeds.

vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
vi.mock('@/lib/api/pendingMessages', () => ({ submitThreadMessage: vi.fn() }));

// The runner's SubscriptionSignInRequired, verbatim.
const DETAIL =
  "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, choose " +
  'Sign in to ChatGPT, finish signing in there, and send your message again. A sign-in ' +
  "lasts while this chat's sandbox runs. (subscription_sign_in_required)";

const CONFIG = agentConfig({
  subscription_sources: [
    {
      id: 'sub_codex',
      name: 'ChatGPT',
      agent: 'Codex',
      models: ['gpt-5.5'],
      model_runtimes: { 'gpt-5.5': ['codex'] },
      model_efforts: {},
    },
  ],
});

function failedTurn(fields: Partial<AgentJobApi> = {}): AgentJob {
  return toDisplayJob(
    {
      ...RUNNING_JOB,
      runtime: 'codex',
      model_connection_id: 'sub_codex',
      task_prompt: 'fix the flaky test',
      state: 'failed',
      conversation_state: 'failed',
      detail: DETAIL,
      ...fields,
    },
    {},
  );
}

function pendingQueue(fields: Partial<PendingQueue> = {}): PendingQueue {
  return {
    messages: [],
    pausedReason: null,
    loaded: true,
    refreshError: null,
    latestJobId: 'ajob_1',
    latestTurnNo: 1,
    latestJobState: 'failed',
    busyIds: new Set(),
    resuming: false,
    canSendNow: false,
    apply: vi.fn(),
    hold: vi.fn(),
    release: vi.fn(),
    save: vi.fn(),
    remove: vi.fn(),
    sendNow: vi.fn(),
    resume: vi.fn(),
    refresh: vi.fn().mockResolvedValue(undefined),
    ...fields,
  };
}

function render(
  job: AgentJob,
  {
    queue = pendingQueue(),
    config = CONFIG,
  }: { queue?: PendingQueue; config?: AgentConfigApi | null } = {},
) {
  const requestSignIn = vi.fn();
  const onError = vi.fn();
  const hook = renderHook(
    (props: { job: AgentJob; queue: PendingQueue }) =>
      useSignInAgain({ ...props, config, panels: { requestSignIn }, onError }),
    { initialProps: { job, queue } },
  );
  return { ...hook, requestSignIn, onError, queue };
}

const NEXT_TURN: ThreadMessageResultApi = {
  pending: null,
  job: { ...RUNNING_JOB, id: 'ajob_2', parent_job_id: 'ajob_1', turn_no: 2 },
};

beforeEach(() => {
  vi.mocked(submitThreadMessage).mockReset().mockResolvedValue(NEXT_TURN);
});

afterEach(() => {
  cleanup();
});

describe('the sign-in a turn that failed for want of it offers', () => {
  it('opens the sign-in, then sends the message again once the login succeeds', async () => {
    const { result, requestSignIn, queue } = render(failedTurn());
    expect(result.current.outcome).toMatchObject({
      agent: 'Codex',
      account: 'ChatGPT',
      resend: 'auto',
    });

    // A sign-in the failed turn did not start sends nothing.
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();

    act(() => result.current.outcome?.onSignIn());
    expect(requestSignIn).toHaveBeenCalledOnce();
    expect(submitThreadMessage).not.toHaveBeenCalled();

    act(() => result.current.signedIn());
    await waitFor(() => expect(queue.apply).toHaveBeenCalledWith(NEXT_TURN));
    // As the next turn of the same conversation, only while the failed turn
    // is still its latest, and once: a lost answer asked again finds this one.
    expect(submitThreadMessage).toHaveBeenCalledWith(
      'athr_1',
      { prompt: 'fix the flaky test', require_idle: true, expected_latest_job_id: 'ajob_1' },
      { requestId: signInResendRequestId('athr_1', 'ajob_1') },
    );

    act(() => result.current.signedIn());
    expect(submitThreadMessage).toHaveBeenCalledOnce();
  });

  it.each([
    ['a later turn', pendingQueue({ latestJobId: 'ajob_2' })],
    ['a message waiting', pendingQueue({ messages: [{ id: 'pm_1' } as PendingMessageApi] })],
    ['a queue not read yet', pendingQueue({ loaded: false, latestJobId: null })],
  ])('leaves the message to its owner behind %s', (_case, queue) => {
    const { result, requestSignIn } = render(failedTurn(), { queue });
    expect(result.current.outcome?.resend).toBe('manual');
    act(() => result.current.outcome?.onSignIn());
    expect(requestSignIn).toHaveBeenCalledOnce();
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('leaves a goal round, whose prompt is the platform’s, to the goal', () => {
    const goalRound = { ...failedTurn(), goalTurn: {} as AgentJob['goalTurn'] };
    const { result } = render(goalRound);
    expect(result.current.outcome?.resend).toBe('manual');
  });

  it('asks for a message with files to be sent again with them', () => {
    const { result } = render(failedTurn({ attachments: [{ path: 'data.csv', size_bytes: 12 }] }));
    expect(result.current.outcome?.resend).toBe('files');
    act(() => result.current.outcome?.onSignIn());
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('asks for the message by hand when the page holds only a bounded copy of its turn', () => {
    // A transcript page's copy may have lost the prompt's end and its files.
    const { result } = render(failedTurn({ thread_preview: true }));
    expect(result.current.outcome?.resend).toBe('manual');
    act(() => result.current.outcome?.onSignIn());
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it.each([
    ['another failure', failedTurn({ detail: 'agent exited 1: boom' }), CONFIG],
    ['a turn still running', failedTurn({ state: 'running', detail: null }), CONFIG],
    ['an archived chat', failedTurn({ archived_at: '2026-12-09T00:00:00Z' }), CONFIG],
    ['a chat on a model connection', failedTurn({ model_connection_id: 'mconn_test' }), CONFIG],
    ['a configuration not read yet', failedTurn(), null],
  ])('offers nothing for %s', (_case, job, config) => {
    expect(render(job, { config }).result.current.outcome).toBeUndefined();
  });

  it('forgets the message once the conversation moves on before the sign-in ends', () => {
    const { result, rerender } = render(failedTurn());
    act(() => result.current.outcome?.onSignIn());
    rerender({ job: failedTurn(), queue: pendingQueue({ latestJobId: 'ajob_2' }) });
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('sends nothing into another conversation', () => {
    const { result, rerender } = render(failedTurn());
    act(() => result.current.outcome?.onSignIn());
    rerender({ job: failedTurn({ thread_id: 'athr_2' }), queue: pendingQueue() });
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('says so when the conversation moved on as the message went', async () => {
    vi.mocked(submitThreadMessage).mockRejectedValue(
      new APIError('conversation_changed', 'The conversation changed.', 409),
    );
    const { result, onError, queue } = render(failedTurn());
    act(() => result.current.outcome?.onSignIn());
    act(() => result.current.signedIn());
    await waitFor(() => expect(onError).toHaveBeenCalledWith('subscription.resendChanged'));
    expect(queue.refresh).toHaveBeenCalledOnce();
    expect(queue.apply).not.toHaveBeenCalled();
  });

  it('opens the sign-in by itself, once, when a turn it watched ends signed out', async () => {
    const { result, rerender, requestSignIn, queue } = render(
      failedTurn({ state: 'running', detail: null }),
    );
    expect(requestSignIn).not.toHaveBeenCalled();
    rerender({ job: failedTurn(), queue });
    expect(requestSignIn).toHaveBeenCalledOnce();
    rerender({ job: failedTurn(), queue });
    expect(requestSignIn).toHaveBeenCalledOnce();
    // Armed as the card's button arms it: the message goes once signed in.
    act(() => result.current.signedIn());
    await waitFor(() => expect(queue.apply).toHaveBeenCalledWith(NEXT_TURN));
  });

  it('leaves the sign-in to its button on a turn that had ended before the page opened', () => {
    const { rerender, requestSignIn, queue } = render(failedTurn());
    rerender({ job: failedTurn(), queue });
    expect(requestSignIn).not.toHaveBeenCalled();
  });

  it('leaves the sign-in to its button where the message would not go by itself', () => {
    const queue = pendingQueue({ latestJobId: 'ajob_2' });
    const { rerender, requestSignIn } = render(failedTurn({ state: 'running', detail: null }), {
      queue,
    });
    rerender({ job: failedTurn(), queue });
    expect(requestSignIn).not.toHaveBeenCalled();
  });

  it('says so when the message could not be sent again', async () => {
    vi.mocked(submitThreadMessage).mockRejectedValue(new Error(''));
    const { result, onError } = render(failedTurn());
    act(() => result.current.outcome?.onSignIn());
    act(() => result.current.signedIn());
    await waitFor(() => expect(onError).toHaveBeenCalledWith('subscription.resendFailed'));
  });
});
