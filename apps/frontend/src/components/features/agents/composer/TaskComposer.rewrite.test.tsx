// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentJobApi } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { rewritePrompt, type RewritePromptResult } from '@/lib/api/promptRewrite';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';

import { TaskComposer } from './TaskComposer';

// Improve prompt on the new-task page: the result is offered
// beside the draft, and Run stays enabled throughout, sending the draft in the
// box. It used to replace the draft unasked and disable Run while it worked.

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => navigation, usePathname: () => '/' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
}));
vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
  listRepoBranches: vi.fn(),
}));
vi.mock('@/lib/api/environments', () => ({
  listEnvironments: vi.fn(),
  getGlobalEnvironment: vi.fn(),
}));
vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));
vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));
vi.mock('@/lib/api/mcp', () => ({
  listMcpConnections: vi.fn(),
  getMcpConnectionCapabilities: vi.fn(),
}));
vi.mock('@/lib/api/sshServers', () => ({ listSshServers: vi.fn() }));
vi.mock('@/lib/api/promptRewrite', () => ({ rewritePrompt: vi.fn() }));
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

const DRAFT = 'Fix the login bug';
const OPTIMIZED = Array.from(
  { length: 29 },
  (_, line) => `${line + 1}. Check the login flow step ${line + 1} and record what fails.`,
).join('\n');

function deferred() {
  let resolve!: (result: RewritePromptResult) => void;
  const promise = new Promise<RewritePromptResult>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

function taskBox() {
  return screen.getByRole('textbox', { name: 'What should the agent do?' });
}

function runButton() {
  return screen.getByRole('button', { name: /^Run/ });
}

function preview() {
  return screen.queryByRole('region', { name: 'Improved prompt' });
}

/** A repository chosen, a draft typed, the options open: Run is ready before any improvement. */
async function readyToRun() {
  fireEvent.click(await screen.findByRole('button', { name: /^Repository:/ }));
  const dialog = await screen.findByRole('dialog', { name: 'Repository' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
  await screen.findByLabelText('Branch');
  fireEvent.change(taskBox(), { target: { value: DRAFT } });
  await waitFor(() => expect(runButton()).toBeEnabled());
  // The optimizer sits behind Prompt options, as on the task page.
  fireEvent.click(screen.getByRole('button', { name: 'Prompt options' }));
}

function optimize() {
  fireEvent.click(screen.getByRole('button', { name: 'Improve prompt' }));
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  navigation.push.mockReset();
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
  vi.mocked(listEnvironments).mockResolvedValue({
    environments: [],
    globals: {
      id: null,
      name: 'Global',
      repo: null,
      revision: 0,
      variables: [],
      setup_script: '',
      start_script: '',
      verify_script: '',
      actions: [],
    },
  });
  vi.mocked(listRepoBranches).mockResolvedValue({ default: 'dev', branches: ['dev'] });
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['model-a']),
      default_model: 'model-a',
      default_model_connection_id: TEST_CONNECTION,
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(createAgentJob).mockResolvedValue({ id: 'new-job' } as AgentJobApi);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

describe('Improve prompt in the new-task composer', () => {
  it('keeps Run enabled while it works, and Run sends the draft as it is and drops the late result', async () => {
    const request = deferred();
    vi.mocked(rewritePrompt).mockReturnValueOnce(request.promise);
    render(<TaskComposer />);
    await readyToRun();

    optimize();
    // The button shows the work; a screen reader hears it from a status.
    expect(screen.getByRole('button', { name: 'Improving…' })).toBeDisabled();
    expect(screen.getByText('Improving…', { selector: '[role="status"]' })).toBeInTheDocument();
    expect(runButton()).toBeEnabled();
    const signal = vi.mocked(rewritePrompt).mock.calls[0][1];

    fireEvent.click(runButton());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ task_prompt: DRAFT });
    expect(signal?.aborted).toBe(true);
    await act(async () => request.resolve({ kind: 'prompt', prompt: OPTIMIZED }));
    expect(preview()).not.toBeInTheDocument();
    expect(taskBox()).toHaveValue(DRAFT);
  });

  it('offers the result beside the draft with Run still sending the draft until Use this', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    render(<TaskComposer />);
    await readyToRun();

    await act(async () => optimize());
    expect(preview()!.textContent).toBe(OPTIMIZED);
    expect(taskBox()).toHaveValue(DRAFT);
    expect(runButton()).toBeEnabled();

    // Keep mine: the draft goes as typed.
    fireEvent.click(screen.getByRole('button', { name: 'Keep mine' }));
    expect(preview()).not.toBeInTheDocument();
    expect(taskBox()).toHaveValue(DRAFT);
    expect(taskBox()).toHaveFocus();
    fireEvent.click(runButton());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ task_prompt: DRAFT });
  });

  it('puts the result in the box on Use this, and Revert puts the draft back', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    render(<TaskComposer />);
    await readyToRun();
    await act(async () => optimize());

    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
    expect(taskBox()).toHaveValue(OPTIMIZED);
    expect(taskBox()).toHaveFocus();
    expect(runButton()).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
    expect(taskBox()).toHaveValue(DRAFT);
    expect(taskBox()).toHaveFocus();
    expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();

    fireEvent.click(runButton());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ task_prompt: DRAFT });
  });

  it('sends the improved prompt once it is used', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    render(<TaskComposer />);
    await readyToRun();
    await act(async () => optimize());
    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));

    fireEvent.click(runButton());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ task_prompt: OPTIMIZED });
  });
});
