// @vitest-environment jsdom
// First, so the hoisted mock of the API client can use it.
import { agentConfig } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentThreadEventApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { transcriptPresentationDefaultKey } from './conversation/transcriptPresentation';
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
  // The inspector asks for the selected call's measurement; none is enough.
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

function stored(
  id: number,
  eventType: string,
  payload: Record<string, unknown>,
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-a',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: `2026-08-19T10:00:0${id}.000Z`,
  };
}

/** One assistant message and the call it made: the turn's steps 2 and 3. */
const EVENTS = [
  stored(1, 'message', { text: 'Running the tests.', usage_id: 'msg_1' }),
  stored(2, 'tool_use', {
    id: 't1',
    name: 'Bash',
    input: { command: 'pytest -q' },
    usage_id: 'msg_1',
  }),
  stored(3, 'tool_result', { tool_use_id: 't1', content: '2 passed' }),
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

/** The trajectory in Chinese, with the Bash call's details open. */
async function openCallDetails() {
  render(
    <LocaleProvider>
      <JobDetail job={JOB} events={EVENTS} threadJobs={[]} />
    </LocaleProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: '轨迹' }));
  fireEvent.click(await screen.findByText('Bash'));
  const inspector = document.getElementById('job-inspector-pane')!;
  const close = await within(inspector).findByRole('button', { name: '关闭详情' });
  await waitFor(() => expect(close).toHaveFocus());
  return { inspector, close };
}

describe('the step details in Chinese', () => {
  it('take focus when the reader picks another step in the list', async () => {
    const { inspector, close } = await openCallDetails();
    // The message's row in the step list, found by what it says, so a miss names it.
    const message = within(screen.getByRole('region', { name: '轨迹' })).getByRole('button', {
      name: /Running the tests/,
    });
    message.focus();
    fireEvent.click(message);

    expect(inspector).toHaveTextContent('Running the tests.');
    expect(close).toHaveFocus();
  });

  it('take focus when the link the reader followed inside them goes away', async () => {
    const { inspector, close } = await openCallDetails();
    // The call's hierarchy names the message that made it; reading that
    // message replaces the call's details, the link with them.
    const link = within(inspector).getByRole('button', { name: '助手消息 ›' });
    link.focus();
    fireEvent.click(link);

    expect(link).not.toBeInTheDocument();
    expect(inspector).toHaveTextContent('Running the tests.');
    expect(close).toHaveFocus();
  });

  it('keep focus when the reader clears the search that hid their step', async () => {
    const { inspector, close } = await openCallDetails();
    // Only the message says "Running", so the search hides the Bash call.
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索步骤' }), {
      target: { value: 'Running' },
    });
    const clear = within(inspector).getByRole('button', { name: '清除搜索' });
    clear.focus();
    fireEvent.click(clear);

    // The note goes, the button with it; the reader stays in the details.
    expect(clear).not.toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: '搜索步骤' })).toHaveValue('');
    expect(close).toHaveFocus();
  });
});

describe('a tool call chip in Chat', () => {
  it('opens the call’s own step, not the message that made it', async () => {
    // The transcript's rows, as the adapter reads `EVENTS`.
    const job: AgentJob = {
      ...JOB,
      events: [
        { kind: 'message', text: 'Running the tests.', attemptNo: 1, sourceEventId: 1 },
        {
          kind: 'tool_use',
          tool: 'Bash',
          id: 't1',
          detail: 'pytest -q',
          input: { command: 'pytest -q' },
          output: ['2 passed'],
          resultState: 'received',
          attemptNo: 1,
          sourceEventId: 2,
        },
      ],
    };
    // Standard draws a finished run's calls as chips; Compact, the level of an
    // account with no choice, folds them.
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    render(
      <LocaleProvider>
        <JobDetail job={job} events={EVENTS} threadJobs={[]} userId="reader" />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: '查看Bash: pytest -q' }));

    const inspector = document.getElementById('job-inspector-pane')!;
    // The call's details lead up to the message through Hierarchy.
    expect(
      await within(inspector).findByRole('button', { name: '助手消息 ›' }),
    ).toBeInTheDocument();
    expect(inspector).not.toHaveTextContent('Running the tests.');
  });
});
