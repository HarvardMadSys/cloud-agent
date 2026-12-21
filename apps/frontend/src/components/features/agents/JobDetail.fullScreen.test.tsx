// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cancelAgentJob, getAgentJobFiles } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/ajob_full',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['qwen-test']),
      github_connected: true,
    }),
  ),
  getAgentJob: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGit: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGitMetadata: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentAttemptTelemetry: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  getAgentJobFiles: vi.fn(),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [] }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn().mockImplementation(async (threadId: string) => ({
    thread_id: threadId,
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'ajob_full',
    latest_turn_no: 1,
    latest_job_state: 'running',
  })),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

/** A run still working, so an Escape that reaches the page would stop it. */
const RUNNING: AgentJob = {
  id: 'ajob_full',
  threadId: 'ajob_full',
  turnNo: 1,
  title: 'Write the schema notes',
  prompt: 'Write the schema notes',
  state: 'running',
  conversationState: 'running',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/ajob_full',
  runtime: 'claude-code',
  model: 'qwen-test',
  modelConnectionId: TEST_CONNECTION,
  sandbox: 'container',
  attempts: [{ no: 1, status: 'live' }],
  currentAttemptNo: 1,
  events: [],
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

beforeEach(() => {
  vi.mocked(cancelAgentJob)
    .mockReset()
    .mockResolvedValue({ id: 'ajob_full', state: 'running', cancel_requested: true });
  vi.mocked(getAgentJobFiles)
    .mockReset()
    .mockResolvedValue({ path: '', kind: 'directory', entries: [] });
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

function openWorkspace() {
  render(<JobDetail job={RUNNING} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
  return screen.getByRole('region', { name: 'Task workspace' });
}

function showFiles(workspace: HTMLElement) {
  const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
  fireEvent.click(within(views).getByRole('tab', { name: 'Files' }));
}

describe('the workspace in full screen', () => {
  it('takes the whole window, and gives the page back from the same button', () => {
    const workspace = openWorkspace();
    expect(workspace).not.toHaveAttribute('data-full-screen');
    expect(screen.getByRole('separator', { name: 'Resize workspace' })).toBeInTheDocument();

    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));

    expect(workspace).toHaveAttribute('data-full-screen', 'true');
    expect(workspace).toHaveClass('fixed', 'inset-0');
    expect(workspace).not.toHaveClass('lg:w-[var(--job-workspace-width)]');
    // A pane that fills the window has no width to drag.
    expect(screen.queryByRole('separator', { name: 'Resize workspace' })).not.toBeInTheDocument();
    const exit = within(workspace).getByRole('button', { name: 'Exit full screen' });
    expect(exit).toHaveAttribute('title', 'Exit full screen · Esc');

    exit.focus();
    fireEvent.click(exit);

    expect(workspace).not.toHaveAttribute('data-full-screen');
    expect(workspace).not.toHaveClass('fixed');
    expect(screen.getByRole('separator', { name: 'Resize workspace' })).toBeInTheDocument();
    // The same button, kept: the panels inside were not rebuilt.
    expect(within(workspace).getByRole('button', { name: 'Full screen' })).toBe(exit);
    expect(exit).toHaveFocus();
  });

  it('leaves full screen on Escape, which then stops nothing', async () => {
    const workspace = openWorkspace();
    showFiles(workspace);
    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));
    const pathBox = await within(workspace).findByRole('textbox', {
      name: 'Repository-relative file or folder path',
    });

    // Escape in a text box belongs to the box: the workspace stays.
    pathBox.focus();
    fireEvent.keyDown(pathBox, { key: 'Escape' });
    expect(workspace).toHaveAttribute('data-full-screen', 'true');

    // Held down, the key repeats; only its first press counts.
    fireEvent.keyDown(workspace, { key: 'Escape', repeat: true });
    expect(workspace).toHaveAttribute('data-full-screen', 'true');

    workspace.focus();
    fireEvent.keyDown(workspace, { key: 'Escape' });
    expect(workspace).not.toHaveAttribute('data-full-screen');

    // The run's own Escape never saw the key that left full screen.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();
  });

  it('lets the Files pane fill its panel, beside the conversation and in full screen', async () => {
    const workspace = openWorkspace();
    showFiles(workspace);
    const files = await within(workspace).findByLabelText('Workspace files');
    // It has no height or frame of its own: the panel's edges are its edges.
    expect(files).toHaveClass('h-full');
    expect(files).not.toHaveClass('h-[36rem]', 'rounded-xl', 'border');

    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));

    expect(files).toHaveClass('h-full');
    expect(files).not.toHaveClass('h-[36rem]', 'rounded-xl', 'border');
  });

  it('ends with the workspace, so it opens again beside the conversation', async () => {
    const workspace = openWorkspace();
    fireEvent.click(within(workspace).getByRole('button', { name: 'Full screen' }));

    fireEvent.click(within(workspace).getByRole('button', { name: 'Close sidebar' }));

    await waitFor(() => expect(workspace).not.toBeVisible());
    expect(workspace).not.toHaveAttribute('data-full-screen');
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    expect(screen.getByRole('region', { name: 'Task workspace' })).not.toHaveAttribute(
      'data-full-screen',
    );
    expect(
      within(screen.getByRole('region', { name: 'Task workspace' })).getByRole('button', {
        name: 'Full screen',
      }),
    ).toBeInTheDocument();
  });
});

describe('the workspace beside the conversation', () => {
  it('closes on Escape before the run could stop, and gives focus back to its button', async () => {
    render(<JobDetail job={RUNNING} />);
    const toggle = screen.getByRole('button', { name: 'Open workspace' });
    toggle.focus();
    fireEvent.click(toggle);
    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    // Opening it puts the reader on its views; Escape there is about the pane.
    const git = within(workspace).getByRole('tab', { name: /^Git/ });
    git.focus();
    fireEvent.keyDown(git, { key: 'Escape' });

    expect(workspace).toHaveAttribute('hidden');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Open workspace' })).toHaveFocus(),
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(cancelAgentJob).not.toHaveBeenCalled();

    // With no panel left open, Escape is the run's Stop again.
    fireEvent.keyDown(screen.getByRole('button', { name: 'Open workspace' }), { key: 'Escape' });
    await waitFor(() => expect(cancelAgentJob).toHaveBeenCalledTimes(1));
  });

  it('opens on Files, not Git, for a conversation without a repository', async () => {
    const scratch = { ...RUNNING, threadId: 'ajob_scratch', repo: TEMPORARY_WORKSPACE };
    render(<JobDetail job={scratch} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open workspace' }));
    const workspace = screen.getByRole('region', { name: 'Task workspace' });

    const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
    expect(within(views).getByRole('tab', { name: 'Files' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(await within(workspace).findByText('No files yet')).toBeVisible();
    // The Git view, with no repository to show, is not even drawn.
    expect(within(workspace).queryByLabelText('Git workspace')).not.toBeInTheDocument();
  });
});
