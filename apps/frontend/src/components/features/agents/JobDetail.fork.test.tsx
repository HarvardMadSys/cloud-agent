// @vitest-environment jsdom
import { agentConfig, offering } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { forkAgentJob } from '@/lib/api/agents';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

// Fork and Edit & rewind make a task that shares this one's workspace, so
// both ask first, in the app's own dialog rather than the browser's confirm().
// The copy's header then says which task it was copied from.

const navigation = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  usePathname: () => '/ajob_1',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  forkAgentJob: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
    }),
  ),
  getAgentAttemptTelemetry: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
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
  getThreadQueue: vi.fn().mockResolvedValue({
    thread_id: 'ajob_1',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'ajob_1',
    latest_turn_no: 2,
    latest_job_state: 'succeeded',
  }),
}));

const HISTORY = [
  { id: 1, role: 'user' as const, content: 'Earlier question', jobId: 'ajob_0', createdAt: null },
  {
    id: 2,
    role: 'assistant' as const,
    content: 'Earlier answer',
    jobId: 'ajob_0',
    createdAt: null,
  },
];

/** A settled second turn in a shared workspace, which can be forked or rewound. */
function task(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'ajob_1',
    threadId: 'ajob_1',
    turnNo: 2,
    title: 'Current task',
    prompt: 'Current task prompt',
    state: 'done',
    conversationState: 'idle',
    repo: 'owner/repository',
    baseRef: 'dev',
    baseSha: 'abcdef1',
    branch: 'agent/ajob_1',
    runtime: 'claude-code',
    model: 'qwen-test',
    modelConnectionId: 'mconn_owner',
    sandbox: 'container',
    sandboxId: 'asbx_1',
    workspaceShared: true,
    nativeForkAvailable: true,
    attempts: [{ no: 1, status: 'finished' }],
    currentAttemptNo: 1,
    events: [{ kind: 'message', text: 'Final answer', attemptNo: 1 }],
    threadMessages: HISTORY,
    historyTurns: [
      {
        jobId: 'ajob_0',
        turnNo: 1,
        state: 'done',
        forkable: true,
        messages: HISTORY,
        events: [{ kind: 'message', text: 'Earlier answer', attemptNo: 1 }],
      },
    ],
    diffFiles: [],
    diffStat: { add: 0, del: 0 },
    gates: [],
    ...overrides,
  };
}

const dialog = () => screen.getByRole('alertdialog');
const forkFromMenu = () => {
  fireEvent.click(screen.getByRole('button', { name: 'Task actions' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Fork' }));
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(forkAgentJob).mockResolvedValue({ id: 'ajob_fork' } as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('asking before a Fork', () => {
  it('explains the shared workspace in the app’s dialog and forks only on Fork', async () => {
    const confirm = vi.spyOn(globalThis, 'confirm');
    render(<JobDetail job={task()} userId="owner" />);

    forkFromMenu();

    expect(dialog()).toHaveAccessibleName('Fork into the shared workspace?');
    expect(dialog()).toHaveAccessibleDescription(
      expect.stringContaining('the same sandbox and the same files, Git included'),
    );
    expect(dialog()).toHaveTextContent(/conflict or overwrite each other/);
    expect(within(dialog()).getByRole('button', { name: 'Fork' })).toHaveFocus();
    expect(forkAgentJob).not.toHaveBeenCalled();

    fireEvent.click(within(dialog()).getByRole('button', { name: 'Fork' }));

    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_1'));
    expect(navigation.push).toHaveBeenCalledWith('/ajob_fork');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(confirm).not.toHaveBeenCalled();
  });

  it.each([
    ['Cancel', () => fireEvent.click(within(dialog()).getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => fireEvent.keyDown(dialog(), { key: 'Escape' })],
  ])('makes nothing when the owner answers %s', (_answer, answer) => {
    render(<JobDetail job={task()} userId="owner" />);
    forkFromMenu();

    answer();

    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(forkAgentJob).not.toHaveBeenCalled();
    expect(navigation.push).not.toHaveBeenCalled();
  });

  it('asks the same before an Edit & rewind and keeps the edited prompt for the copy', async () => {
    render(<JobDetail job={task()} userId="owner" />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit & rewind' }));

    expect(dialog()).toHaveAccessibleName('Edit & rewind into the shared workspace?');
    expect(sessionStorage.getItem('agent-rewind-draft-ajob_fork')).toBeNull();
    fireEvent.click(within(dialog()).getByRole('button', { name: 'Edit & rewind' }));

    await waitFor(() => expect(forkAgentJob).toHaveBeenCalledWith('ajob_0'));
    expect(sessionStorage.getItem('agent-rewind-draft-ajob_fork')).toBe('Current task prompt');
    expect(navigation.push).toHaveBeenCalledWith('/ajob_fork');
  });
});

describe('the copy’s header', () => {
  it('says which task it was forked from and links back to it', () => {
    render(
      <JobDetail
        job={task({ forkedFrom: { jobId: 'ajob_source', title: 'Original task' } })}
        userId="owner"
      />,
    );

    const header = screen.getByRole('banner');
    expect(header).toHaveTextContent('Forked from Original task');
    expect(within(header).getByRole('link', { name: 'Original task' })).toHaveAttribute(
      'href',
      '/ajob_source',
    );
  });

  it('says nothing for a task that is no copy', () => {
    render(<JobDetail job={task()} userId="owner" />);

    expect(screen.getByRole('banner')).not.toHaveTextContent('Forked from');
  });
});
