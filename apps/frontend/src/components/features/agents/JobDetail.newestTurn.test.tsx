// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import { soleTurnConversationState } from '@/test/conversationState';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import {
  getThreadQueue,
  submitThreadMessage,
  type ThreadMessageResultApi,
  type ThreadQueueApi,
} from '@/lib/api/pendingMessages';

import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/job-1',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn(),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  getAgentJobFiles: vi.fn().mockResolvedValue({ path: '', kind: 'directory', entries: [] }),
  getAgentJobGit: vi.fn().mockResolvedValue({ available: false }),
  getAgentJobGitMetadata: vi.fn().mockResolvedValue({ available: false, changes: [] }),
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

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue({ skills: [] }) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn(),
  submitThreadMessage: vi.fn(),
}));

function turn(no: number, overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: `job-${no}`,
    turnNo: no,
    threadId: 'thread',
    title: 'Parser',
    prompt: 'Write the parser',
    state: 'done',
    conversationState: soleTurnConversationState(overrides.state ?? 'done'),
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/task',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: TEST_CONNECTION,
    sandbox: 'container',
    attempts: [{ no: 1, status: 'finished' }],
    currentAttemptNo: 1,
    events: [],
    diffFiles: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
    ...overrides,
  };
}

/** What a queue read answers: nothing waiting, and the newest turn. */
function queue(latest: number): ThreadQueueApi {
  return {
    thread_id: 'thread',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: `job-${latest}`,
    latest_turn_no: latest,
    latest_job_state: 'succeeded',
    mid_turn_input_supported: false,
  };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(getThreadQueue).mockReset();
  vi.mocked(submitThreadMessage).mockReset();
  window.history.replaceState(null, '', '/job-1');
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('puts a sent follow-up in the address in place of the turn it follows', async () => {
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1));
  vi.mocked(submitThreadMessage).mockResolvedValue({
    pending: null,
    job: { id: 'job-2' } as NonNullable<ThreadMessageResultApi['job']>,
  });
  const push = vi.spyOn(window.history, 'pushState');
  const length = window.history.length;
  render(<JobDetail job={turn(1)} userId="alice" />);

  fireEvent.change(screen.getByLabelText('Add a follow-up'), {
    target: { value: 'Now handle empty input' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));

  // A reload opens the follow-up, and Back leaves the conversation rather than
  // opening the turn before it, which the page would only move on from again.
  await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
  expect(push).not.toHaveBeenCalled();
  expect(window.history.length).toBe(length);
});

it('moves to a newer turn a queue read reports, though no message of this page became it', async () => {
  // Started elsewhere: a goal's next round, another tab, or a send whose
  // answer this page never applied.
  vi.mocked(getThreadQueue).mockResolvedValue(queue(2));
  const length = window.history.length;
  render(<JobDetail job={turn(1)} userId="alice" />);

  await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
  expect(window.history.length).toBe(length);
});

it('stays on its turn when a queue read trails it', async () => {
  window.history.replaceState(null, '', '/job-2');
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1));
  render(<JobDetail job={turn(2, { prompt: 'Now handle empty input' })} userId="alice" />);

  await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread'));
  expect(window.location.pathname).toBe('/job-2');
});

it('draws a message sent into the newest turn once, in place, when the turn kept its stored copy', async () => {
  // A turn cancelled before it replied has no reply in its log, so the page
  // also draws its stored copy, which holds the message sent into it.
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1));
  const job = turn(1, {
    state: 'cancelled',
    historyTurns: [],
    historyIncludesPrompt: true,
    threadMessages: [
      { id: 7, role: 'user', content: 'Write the parser', jobId: 'job-1', createdAt: null },
      {
        id: 8,
        role: 'user',
        content: 'Handle empty input too',
        jobId: 'job-1',
        createdAt: null,
        midTurn: true,
      },
    ],
    events: [
      { kind: 'tool_use', tool: 'Bash', detail: 'ls', attemptNo: 1, sourceEventId: 4 },
      { kind: 'user_message', text: 'Handle empty input too', attemptNo: 1, sourceEventId: 5 },
    ],
  });
  render(<JobDetail job={job} userId="alice" />);

  await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread'));
  expect(screen.getAllByText('Write the parser')).toHaveLength(1);
  expect(screen.getAllByText('Handle empty input too')).toHaveLength(1);
  // The one left is the log's row, among the turn's activity.
  const activity = screen.getByLabelText('Agent activity');
  expect(within(activity).getByText('Handle empty input too')).toBeInTheDocument();
  expect(document.querySelectorAll('[data-steer-badge]')).toHaveLength(1);
});
