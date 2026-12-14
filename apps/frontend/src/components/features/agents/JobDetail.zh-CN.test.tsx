// @vitest-environment jsdom
// First, so the hoisted mock of the API client can use it.
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentConfig, type AgentThreadEventApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/job-a',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      github_connected: true,
    }),
  ),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  // The step details ask for the selected call's measurement; none is enough.
  getAgentAttemptTelemetry: vi.fn().mockResolvedValue({
    attempt_id: 1,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    duration_ms: null,
    resources: null,
  }),
  getAgentJobGit: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGitMetadata: vi.fn().mockRejectedValue(new Error('offline')),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [], attempt_id: 1 }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
  getThreadQueue: vi.fn().mockResolvedValue({
    thread_id: 'thread-a',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'job-a',
    latest_turn_no: 1,
    latest_job_state: 'succeeded',
    mid_turn_input_supported: true,
  }),
}));

const JOB: AgentJob = {
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Task thread-a',
  prompt: 'Fix the issue',
  state: 'done',
  conversationState: 'idle',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/task',
  runtime: 'claude-code',
  model: 'qwen-test',
  sandbox: 'container',
  attempts: [{ no: 1, status: 'finished' }],
  currentAttemptNo: 1,
  turnNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

const EVENTS: AgentThreadEventApi[] = [
  {
    id: 1,
    job_id: 'job-a',
    turn_no: 1,
    attempt_id: 1,
    seq: 1,
    event_type: 'tool_use',
    payload: { id: 't1', name: 'Bash', input: { command: 'pytest -q' } },
    created_at: '2026-08-19T10:00:00.000Z',
  },
  {
    id: 2,
    job_id: 'job-a',
    turn_no: 1,
    attempt_id: 1,
    seq: 2,
    event_type: 'tool_result',
    payload: { tool_use_id: 't1', content: '2 passed' },
    created_at: '2026-08-19T10:00:05.000Z',
  },
];

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('the chat in Chinese', () => {
  it('names the conversation and the agent’s activity in it', async () => {
    render(
      <LocaleProvider>
        <JobDetail job={JOB} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );

    expect(await screen.findByRole('region', { name: '任务进度' })).toBeInTheDocument();
    expect(screen.getByLabelText('Agent 活动')).toBeInTheDocument();
  });
});

describe('a failed request in Chinese', () => {
  // An error body without a message gives an APIError with no words of its own;
  // the page says its own, in the reader's language, rather than nothing.
  const SENDABLE: AgentJob = { ...JOB, modelConnectionId: TEST_CONNECTION };

  beforeEach(() => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      agentConfig({
        repos: ['owner/repository'],
        runtimes: ['claude-code'],
        ...offering(['qwen-test']),
        github_connected: true,
      }),
    );
  });

  it('says the message was not sent', async () => {
    vi.mocked(submitThreadMessage).mockRejectedValueOnce(
      new APIError('conversation_busy', '', 409),
    );
    render(
      <LocaleProvider>
        <JobDetail job={SENDABLE} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );
    const box = await screen.findByLabelText('添加后续消息');
    fireEvent.change(box, { target: { value: 'Run the tests again' } });
    await waitFor(() => expect(screen.getByRole('button', { name: '发送' })).toBeEnabled());
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByText('无法发送这条消息。')).toBeInTheDocument();
  });
});
