// @vitest-environment jsdom
// First, so the hoisted mock of the API client can use it.
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { optionNames } from '@/components/ui/__tests__/select';
import { cancelAgentJob, getAgentConfig, type AgentThreadEventApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { JobDetail } from './JobDetail';
import type { AgentEvent, AgentJob } from './types';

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

// Two delegations: one the model described, and one it only asked for.
const DELEGATIONS: AgentEvent[] = [
  {
    kind: 'tool_use',
    tool: 'Agent',
    id: 'toolu_audit',
    detail: 'Audit old code',
    input: { description: 'Audit old code', prompt: 'Look for dead code.' },
    attemptNo: 1,
    sourceEventId: 501,
  },
  {
    kind: 'tool_use',
    tool: 'spawn_agent',
    id: 'spawn_tests',
    detail: '',
    input: { prompt: 'Check the tests.' },
    attemptNo: 1,
    sourceEventId: 502,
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

describe('the trajectory’s details in Chinese', () => {
  it('names the region beside the steps for what it shows', async () => {
    render(
      <LocaleProvider>
        <JobDetail job={JOB} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '轨迹' }));

    fireEvent.click(await screen.findByText('Bash'));
    const step = screen.getByRole('region', { name: '步骤详情' });
    await within(step).findByRole('button', { name: '关闭详情' });
    expect(screen.getByRole('separator', { name: '调整步骤详情宽度' })).toHaveAttribute(
      'title',
      '调整步骤详情宽度（双击复位）',
    );

    fireEvent.click(screen.getByRole('button', { name: '运行详情 ›' }));
    expect(screen.getByRole('region', { name: '运行详情' })).toBe(step);
    expect(screen.queryByRole('region', { name: '步骤详情' })).not.toBeInTheDocument();
  });

  it('names the agents its steps can come from in Chinese', async () => {
    render(
      <LocaleProvider>
        <JobDetail job={{ ...JOB, events: DELEGATIONS }} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '轨迹' }));

    const source = await screen.findByRole('combobox', { name: '步骤来源' });
    expect(optionNames(source)).toEqual([
      '全部 Agent',
      '第 1 轮 · Audit old code',
      '第 1 轮 · 启动子 Agent',
    ]);
  });
});

describe('the workspace in Chinese', () => {
  it('names the pane and the seam that resizes it', async () => {
    render(
      <LocaleProvider>
        <JobDetail job={JOB} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '打开工作区' }));

    expect(screen.getByRole('region', { name: '任务工作区' })).toBeInTheDocument();
    expect(screen.getByRole('separator', { name: '调整工作区宽度' })).toHaveAttribute(
      'title',
      '调整工作区宽度（双击复位）',
    );
  });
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

  it('names the subagent each delegation switches to as the subagents window does', async () => {
    render(
      <LocaleProvider>
        <JobDetail job={{ ...JOB, events: DELEGATIONS }} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );

    const names = (buttons: HTMLElement[]) =>
      buttons.map((button) => button.getAttribute('aria-label'));
    const switches = await screen.findAllByRole('button', { name: /^切换到子 Agent：/ });
    const panel = screen.getByRole('region', { name: '任务和子 Agent' });
    const calls = switches.filter((button) => !panel.contains(button));
    // By the task the model gave it, or else by what the call does.
    expect(names(calls)).toEqual([
      '切换到子 Agent：Audit old code',
      '切换到子 Agent：启动子 Agent',
    ]);
    expect(names(within(panel).getAllByRole('button', { name: /^切换到子 Agent：/ }))).toEqual(
      names(calls),
    );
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

  it('says dropped files could not be read', async () => {
    render(
      <LocaleProvider>
        <JobDetail job={SENDABLE} events={EVENTS} threadJobs={[]} />
      </LocaleProvider>,
    );
    const box = await screen.findByLabelText('添加后续消息');
    // A drop the browser cannot list, failing in the browser's own English.
    const unreadable = {
      kind: 'file',
      webkitGetAsEntry: () => {
        throw new Error('The requested file could not be read');
      },
    };
    fireEvent.drop(box.closest('form')!, {
      dataTransfer: { files: [], items: [unreadable], types: ['Files'] },
    });

    expect(await screen.findByText('无法读取拖入的文件')).toBeInTheDocument();
    expect(screen.queryByText(/could not be read/)).toBeNull();
  });

  it('says watching the PR did not start', async () => {
    vi.mocked(submitThreadMessage).mockRejectedValueOnce(
      new APIError('conversation_busy', '  ', 409),
    );
    render(
      <LocaleProvider>
        <JobDetail
          job={{ ...SENDABLE, prUrl: 'https://github.com/owner/repository/pull/7' }}
          events={EVENTS}
          threadJobs={[]}
          userId="alice"
        />
      </LocaleProvider>,
    );
    const watch = await screen.findByRole('button', { name: '关注 PR 并合并' });
    await waitFor(() => expect(watch).toBeEnabled());
    fireEvent.click(watch);

    expect(await screen.findByText('无法开始关注此 PR。')).toBeInTheDocument();
  });

  it('says the run did not stop', async () => {
    vi.mocked(cancelAgentJob).mockRejectedValueOnce(new APIError('conversation_busy', '', 409));
    render(
      <LocaleProvider>
        <JobDetail
          job={{ ...SENDABLE, state: 'running', conversationState: 'running' }}
          events={EVENTS}
          threadJobs={[]}
        />
      </LocaleProvider>,
    );
    await screen.findByRole('region', { name: '任务进度' });
    fireEvent.keyDown(window, { key: 'Escape' });

    expect(await screen.findByText('无法停止这次运行')).toBeInTheDocument();
  });
});
