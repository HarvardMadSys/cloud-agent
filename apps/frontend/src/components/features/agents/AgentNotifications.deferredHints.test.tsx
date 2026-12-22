// @vitest-environment jsdom
import { deferred } from '@/test/deferred';
import { notificationPage, watchedJob as job } from '@/test/notificationState';
import { act, cleanup, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getAgentJob, getAgentNotificationState, type AgentJobApi } from '@/lib/api/agents';
import { listThreadQuestions, type AgentQuestionsApi } from '@/lib/api/questions';
import {
  receiveHint,
  receiveJobChange,
  receiveSync,
  resetAgentPush,
  PUSH_BATCH_MS,
} from './agentPush';
import { useAgentNotifications, type AgentNotice } from './AgentNotifications';
import { AgentReadProvider } from './AgentReadProvider';

vi.mock('@/lib/api/agents', () => ({
  getAgentJob: vi.fn(),
  getAgentNotificationState: vi.fn(),
  listAgentConversations: vi.fn(),
}));
vi.mock('@/lib/api/questions', () => ({ listThreadQuestions: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'owner' } } }),
  useT: () => (key: string) => key,
}));
vi.mock('./notificationPreferences', () => ({
  NOTIFICATION_PERMISSION_EVENT: 'agent:notification-permission',
  useNotificationPreferences: () => [{ enabled: true, questions: true, turns: true }],
}));

const list = vi.mocked(getAgentNotificationState);
const get = vi.mocked(getAgentJob);
const questions = vi.mocked(listThreadQuestions);
const notify = vi.fn<(notice: AgentNotice) => boolean>(() => true);

const page = (jobs: AgentJobApi[]) => notificationPage(jobs);

async function mount() {
  let result!: ReturnType<typeof renderHook>;
  const wrapper = ({ children }: { children: ReactNode }) => (
    <AgentReadProvider userId="owner">{children}</AgentReadProvider>
  );
  await act(async () => {
    result = renderHook(
      () => useAgentNotifications('owner', { enabled: true, questions: true, turns: true }, notify),
      { wrapper },
    );
  });
  return result;
}

async function changed(next: AgentJobApi) {
  get.mockRejectedValueOnce(new Error('temporary detail read failure'));
  await act(async () => {
    receiveJobChange({
      id: next.id,
      thread_id: next.thread_id ?? undefined,
      state: next.state,
      revision: next.revision,
    });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-10-11T12:00:00Z'));
  resetAgentPush();
  localStorage.clear();
  list.mockReset().mockResolvedValue(page([job()]));
  get.mockReset();
  questions.mockReset().mockResolvedValue({ job_id: 'job-1', attempt_id: 10, questions: [] });
  notify.mockClear();
});

afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('deferred native-question hints', () => {
  it('drains a parked hint after notification-state refresh reconciliation', async () => {
    questions
      .mockResolvedValueOnce({ job_id: 'job-1', attempt_id: 10, questions: [] })
      .mockResolvedValueOnce({
        job_id: 'job-1',
        attempt_id: 10,
        questions: [{ request_id: 'request-after-refresh', questions: [] }],
      });
    await mount();
    expect(questions).toHaveBeenCalledTimes(1);

    await changed(job({ revision: 2 }));
    await act(async () => {
      receiveHint('question', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(questions).toHaveBeenCalledTimes(1);
    expect(notify).not.toHaveBeenCalled();

    list.mockResolvedValueOnce(page([job({ revision: 2 })]));
    await act(async () => {
      receiveSync();
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });

    expect(questions).toHaveBeenCalledTimes(2);
    expect(notify).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        key: expect.stringContaining('request-after-refresh'),
        kind: 'question',
        jobId: 'job-1',
        attemptId: 10,
      }),
    );
  });

  it('consumes a parked hint when an eligible fresh read starts, including on failure', async () => {
    await mount();
    await changed(job({ revision: 2 }));
    await act(async () => {
      receiveHint('question', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(questions).toHaveBeenCalledTimes(1);

    const failedRead = deferred<AgentQuestionsApi>();
    questions.mockReturnValueOnce(failedRead.promise);
    list.mockResolvedValueOnce(page([job({ revision: 2 })]));
    await act(async () => {
      receiveSync();
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(questions).toHaveBeenCalledTimes(2);

    await act(async () => {
      failedRead.reject(new Error('uncached question read failure'));
      await failedRead.promise.catch(() => {});
    });
    expect(questions).toHaveBeenCalledTimes(2);
    expect(notify).not.toHaveBeenCalled();
  });

  it('preserves one new hint arriving during the read started by reconciliation', async () => {
    const active = deferred<AgentQuestionsApi>();
    questions
      .mockResolvedValueOnce({ job_id: 'job-1', attempt_id: 10, questions: [] })
      .mockReturnValueOnce(active.promise);
    await mount();
    await changed(job({ revision: 2 }));
    await act(async () => {
      receiveHint('question', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });

    list.mockResolvedValueOnce(page([job({ revision: 2 })]));
    await act(async () => {
      receiveSync();
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(questions).toHaveBeenCalledTimes(2);

    questions.mockResolvedValueOnce({
      job_id: 'job-1',
      attempt_id: 10,
      questions: [{ request_id: 'request-after-second-hint', questions: [] }],
    });
    await act(async () => {
      receiveHint('question', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    await act(async () => active.resolve({ job_id: 'job-1', attempt_id: 10, questions: [] }));

    expect(questions).toHaveBeenCalledTimes(3);
    expect(notify).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ key: expect.stringContaining('request-after-second-hint') }),
    );
  });

  it('coalesces genuine question hints during an active read into one refresh', async () => {
    const slow = deferred<AgentQuestionsApi>();
    questions.mockReturnValueOnce(slow.promise);
    await mount();
    expect(questions).toHaveBeenCalledTimes(1);

    await act(async () => {
      receiveHint('question', 'thread-1');
      receiveHint('question', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });

    expect(questions).toHaveBeenCalledTimes(2);
  });

  it('drains a question hint after its pending job reconciliation succeeds', async () => {
    await mount();
    expect(questions).toHaveBeenCalledTimes(1);
    const pendingJob = deferred<AgentJobApi>();
    get.mockReturnValueOnce(pendingJob.promise);

    await act(async () => {
      receiveJobChange({ id: 'job-1', state: 'running', revision: 2 });
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    await act(async () => {
      receiveHint('question', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(questions).toHaveBeenCalledTimes(1);

    await act(async () => pendingJob.resolve(job({ revision: 2 })));
    expect(questions).toHaveBeenCalledTimes(2);
  });
});
