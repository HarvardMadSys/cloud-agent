import '@/test/jobDetailPage';
import { pageConfig, threadQueue } from '@/test/jobDetailPage';
import { fireEvent, screen } from '@testing-library/react';
import { expect, vi } from 'vitest';

import {
  forkAgentJob,
  getAgentConfig,
  getAgentJob,
  getAgentJobGit,
  getAgentJobThread,
  getAgentTrajectoryTimings,
  listAllAgentThreadEvents,
  type AgentJobUsageApi,
} from '@/lib/api/agents';
import { getThreadQueue, submitThreadMessage } from '@/lib/api/pendingMessages';
import { APIError } from '@/lib/utils/errors';
import { jobRow, threadFields } from '@/test/agentJobs';
import { offering, TEST_CONNECTION, waitingBody } from '@/test/connectionConfig';
import { displayJob } from '@/test/displayJob';
import { jobUsage } from '@/test/responses';
import { gitView } from '@/test/workspace';

import { installSideChatLocks } from '@/components/features/agents/conversation/sideChatTestSupport';
import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import type { AgentJob } from '@/components/features/agents/types';

/** Keeps Standard, which draws each step of a finished run; Compact folds them. */
export const READER = 'reader';
export const showStandardActivity = () =>
  localStorage.setItem(transcriptPresentationDefaultKey(READER), 'standard');

export function emptyQueue(
  threadId: string,
  latestJobId: string | null = null,
  latestJobState: string | null = latestJobId ? 'succeeded' : null,
) {
  return threadQueue({
    thread_id: threadId,
    latest_job_id: latestJobId,
    latest_job_state: latestJobState,
  });
}

export const AGENT_CONFIG = pageConfig(offering(['qwen-test', 'glm-test']));

export function makeJob(overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    prompt: 'Current task\nwith all of its detail.',
    state: 'running',
    events: [
      { kind: 'lifecycle', text: 'started', attemptNo: 1 },
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'pytest -q',
        output: ['2 passed'],
        attemptNo: 1,
      },
      { kind: 'message', text: 'I found the **cause**.', attemptNo: 1 },
    ],
    diffFiles: ['src/example.ts'],
    diffFileDetails: [
      {
        path: 'src/example.ts',
        add: 1,
        del: 0,
        lines: [{ marker: 'add', text: '+fixed' }],
      },
    ],
    ...overrides,
  });
}

export function openWorkspace() {
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
}

export function addSideChat() {
  fireEvent.click(screen.getByRole('button', { name: 'New side chat' }));
  return screen.getByRole('tabpanel', { name: /^Side chat/ }).dataset.sideChatId!;
}

export function sideChatFixture() {
  installSideChatLocks();
  const source = jobRow({
    id: 'tabs-main',
    thread_id: 'tabs-main-thread',
    sandbox_id: 'tabs-group',
    workspace_shared: true,
    native_state: 'ready',
    native_fork_available: true,
    turn_no: 1,
    revision: 1,
    thread_revision: 1,
    state: 'succeeded',
    conversation_state: 'idle',
    task_prompt: 'Main',
    runtime: 'codex',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
    repo: 'owner/repository',
    current_attempt_id: null,
  });
  const jobs = new Map([[source.id, source]]);
  let forks = 0;
  vi.mocked(getAgentJob).mockImplementation(async (id) => jobs.get(id)!);
  vi.mocked(getAgentJobThread).mockImplementation(async (id) => {
    const job = jobs.get(id)!;
    return {
      ...threadFields(job.thread_id!),
      jobs: [...jobs.values()].filter((row) => row.thread_id === job.thread_id),
      messages: [],
    };
  });
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue([]);
  vi.mocked(forkAgentJob).mockImplementation(async (id) => {
    const child = {
      ...jobs.get(id)!,
      id: `tabs-child-${++forks}`,
      thread_id: `tabs-thread-${forks}`,
      forked_from_job_id: id,
      fork_anchor_job_id: id,
    };
    jobs.set(child.id, child);
    return child;
  });
  vi.mocked(submitThreadMessage).mockImplementation(async (threadId, body) => {
    const latest = [...jobs.values()].filter((row) => row.thread_id === threadId).at(-1)!;
    const child = {
      ...latest,
      id: `${latest.id}-next`,
      turn_no: 2,
      forked_from_job_id: null,
      task_prompt: body.prompt,
    };
    jobs.set(child.id, child);
    return { pending: null, job: child };
  });
  return {
    source,
    jobs,
    job: makeJob({
      id: source.id,
      threadId: source.thread_id!,
      sandboxId: source.sandbox_id!,
      workspaceShared: true,
      state: 'done',
    }),
    userId: 'tabs-owner',
  };
}

export function measuredUsage(): AgentJobUsageApi {
  return jobUsage({ input_tokens: 1200, output_tokens: 80, normalized_input_tokens: 1200 });
}

export const PROVIDED = /a model this deployment provides/;

export const HISTORY = [
  { id: 1, role: 'user' as const, content: 'Earlier question', jobId: 'ajob_0' },
  {
    id: 2,
    role: 'assistant' as const,
    content: 'Earlier answer',
    jobId: 'ajob_0',
  },
];

export function resetJobDetailMocks() {
  vi.resetAllMocks();
  vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(
    new APIError('UNKNOWN_ERROR', 'Not found', 405),
  );
  vi.mocked(getThreadQueue).mockImplementation(async (threadId) => emptyQueue(threadId, 'ajob_1'));
  vi.mocked(getAgentConfig).mockResolvedValue(AGENT_CONFIG);
  vi.mocked(getAgentJobGit).mockResolvedValue(gitView({ available: false }));
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState(null, '', '/ajob_1');
}

export function expectSent(threadId: string, ...message: Parameters<typeof waitingBody>) {
  expect(submitThreadMessage).toHaveBeenCalledWith(threadId, waitingBody(...message));
}
