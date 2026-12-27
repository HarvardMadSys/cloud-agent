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

    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();

    act(() => result.current.outcome?.onSignIn());
    expect(requestSignIn).toHaveBeenCalledOnce();
    expect(submitThreadMessage).not.toHaveBeenCalled();

    act(() => result.current.signedIn());
    await waitFor(() => expect(queue.apply).toHaveBeenCalledWith(NEXT_TURN));
    // The request id makes an answer lost and asked again find this turn.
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
    const { result } = render(
      failedTurn({
        attachments: [{ id: 1, path: 'data.csv', size_bytes: 12, content_type: 'text/csv' }],
      }),
    );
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
    const first = render(failedTurn());
    act(() => first.result.current.outcome?.onSignIn());
    first.unmount();
    const { result } = render(failedTurn({ thread_id: 'athr_2' }));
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
    act(() => result.current.signedIn());
    await waitFor(() => expect(queue.apply).toHaveBeenCalledWith(NEXT_TURN));
  });

  it('leaves the sign-in to its button on a turn that had ended before the page opened', () => {
    const { rerender, requestSignIn, queue } = render(failedTurn());
    rerender({ job: failedTurn(), queue });
    expect(requestSignIn).not.toHaveBeenCalled();
  });

  it('leaves the sign-in to its button when the one the agent holds was refused', () => {
    const detail =
      'ChatGPT did not accept the sign-in that Codex uses in this chat. Codex says: “Expired.” ' +
      'Send your message again. (subscription_sign_in_required)';
    const { result, rerender, requestSignIn, queue } = render(
      failedTurn({ state: 'running', detail: null }),
    );
    rerender({ job: failedTurn({ detail }), queue });
    expect(requestSignIn).not.toHaveBeenCalled();
    act(() => result.current.outcome?.onSignIn());
    act(() => result.current.signedIn());
    expect(submitThreadMessage).toHaveBeenCalledOnce();
  });

  it('opens the sign-in when the one the agent holds is over', () => {
    const detail =
      'Claude did not accept the sign-in that Claude Code uses in this chat. Claude Code says: ' +
      "“Revoked.” Open this chat's Terminal tab. (subscription_sign_in_required)";
    const { rerender, requestSignIn, queue } = render(
      failedTurn({ state: 'running', detail: null }),
    );
    rerender({ job: failedTurn({ detail }), queue });
    expect(requestSignIn).toHaveBeenCalledOnce();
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

describe('the sign-in a running turn waits for', () => {
  const running = () =>
    failedTurn({ state: 'running', conversation_state: 'running', detail: null });
  const waiting = (fields: Partial<AgentJobApi> = {}) =>
    failedTurn({
      state: 'running',
      conversation_state: 'running',
      detail: null,
      waiting_for_sign_in: true,
      ...fields,
    });

  it('opens by itself once, and the turn goes on without its message being sent again', () => {
    const { result, rerender, requestSignIn, queue } = render(running());
    expect(result.current.outcome).toBeUndefined();
    rerender({ job: waiting(), queue });
    expect(requestSignIn).toHaveBeenCalledOnce();
    expect(result.current.outcome).toMatchObject({ waiting: true, account: 'ChatGPT' });

    act(() => result.current.signedIn());
    rerender({ job: running(), queue });
    expect(result.current.outcome).toBeUndefined();
    // The login succeeded and the agent is still signed out: the turn waits again.
    rerender({ job: waiting(), queue });
    expect(requestSignIn).toHaveBeenCalledOnce();
    expect(result.current.outcome).toMatchObject({ waiting: true });
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('opens it for a message with files or behind others, which the turn still holds', () => {
    const queue = pendingQueue({ messages: [{ id: 'pm_1' } as PendingMessageApi] });
    const { rerender, requestSignIn } = render(running(), { queue });
    const attachments = [{ id: 1, path: 'data.csv', size_bytes: 12, content_type: 'text/csv' }];
    rerender({ job: waiting({ attachments }), queue });
    expect(requestSignIn).toHaveBeenCalledOnce();
  });

  it('is left to its button on a page opened during the wait, where a login may be running', () => {
    const { result, requestSignIn } = render(waiting());
    expect(requestSignIn).not.toHaveBeenCalled();
    act(() => result.current.outcome?.onSignIn());
    expect(requestSignIn).toHaveBeenCalledOnce();
  });

  it('sends the message again when the login ends after the turn stopped waiting', async () => {
    const { result, rerender, requestSignIn, queue } = render(running());
    rerender({ job: waiting(), queue });
    rerender({ job: failedTurn(), queue });
    // The login the wait opened is still the one to finish.
    expect(requestSignIn).toHaveBeenCalledOnce();
    act(() => result.current.signedIn());
    await waitFor(() => expect(queue.apply).toHaveBeenCalledWith(NEXT_TURN));
  });

  describe('and ends as its login does', () => {
    /** The login succeeded while the page still showed the wait. */
    function signedInLate() {
      const page = render(running());
      page.rerender({ job: waiting(), queue: page.queue });
      act(() => page.result.current.signedIn());
      expect(submitThreadMessage).not.toHaveBeenCalled();
      return page;
    }

    it('sends the message again, once, when the page then hears that the turn had ended', async () => {
      const { result, rerender, queue } = signedInLate();
      rerender({ job: failedTurn(), queue });
      await waitFor(() => expect(queue.apply).toHaveBeenCalledWith(NEXT_TURN));
      rerender({ job: failedTurn({ revision: 9 }), queue });
      act(() => result.current.signedIn());
      expect(submitThreadMessage).toHaveBeenCalledOnce();
    });

    it('sends nothing for a turn that went on with the login and ended later', () => {
      const { rerender, queue } = signedInLate();
      rerender({ job: running(), queue });
      rerender({ job: waiting(), queue });
      rerender({ job: failedTurn(), queue });
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });

    it('leaves the message to the card when the end comes long after the login', () => {
      const now = vi.spyOn(Date, 'now');
      const { result, rerender, queue } = signedInLate();
      now.mockReturnValue(Date.now() + 60_000);
      rerender({ job: failedTurn(), queue });
      now.mockRestore();
      expect(submitThreadMessage).not.toHaveBeenCalled();
      expect(result.current.outcome?.resend).toBe('auto');
    });

    it('sends nothing for a turn its owner stopped', () => {
      const { rerender, queue } = signedInLate();
      const stopped = { state: 'cancelled', conversation_state: 'idle', detail: null } as const;
      rerender({ job: failedTurn(stopped), queue });
      expect(submitThreadMessage).not.toHaveBeenCalled();
    });
  });

  it.each([
    ['stopped', { state: 'cancelled', conversation_state: 'idle' }],
    ['failed another way', { state: 'failed', conversation_state: 'failed', detail: 'boom' }],
  ] as const)('sends nothing for a turn that was %s', (_case, end) => {
    const { result, rerender, queue } = render(running());
    rerender({ job: waiting(), queue });
    rerender({ job: failedTurn({ detail: null, ...end }), queue });
    act(() => result.current.signedIn());
    expect(submitThreadMessage).not.toHaveBeenCalled();
  });

  it('is offered no more once the turn is being stopped, or on an archived chat', () => {
    expect(render(waiting({ cancel_requested: true })).result.current.outcome).toBeUndefined();
    const archived = waiting({ archived_at: '2026-12-09T00:00:00Z' });
    expect(render(archived).result.current.outcome).toBeUndefined();
  });
});
