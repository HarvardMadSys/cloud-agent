// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createGitHubRepository,
  getAgentConfig,
  listAgentConversations,
  listRepoBranches,
} from '@/lib/api/agents';
import type { AgentConfigApi } from '@/lib/api/agents';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering } from '@/test/connectionConfig';

import { FirstRunProvider } from '../firstRun';
import { TaskComposer } from './TaskComposer';
import { RETURN_REFRESH_MS } from './useComposerConfig';

// The new-task page's checklist ticks from the app's copy of `/config`, and the
// box above it reads `/config` itself, without a page change, on Create
// repository, on the picker's Refresh and on a return to the tab. Each of those
// reads moves the checklist on.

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
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

/** A newcomer with a model and GitHub connected, and no repository granted yet. */
function config(repos: string[] = []): AgentConfigApi {
  return agentConfig({
    repos,
    runtimes: ['claude-code'],
    ...offering(['model-a']),
    default_model: 'model-a',
    github_connected: true,
    github_install_url: '/settings/integrations',
  });
}

function newTaskPage() {
  return render(
    <FirstRunProvider userId="alice">
      <TaskComposer />
    </FirstRunProvider>,
  );
}

async function checklistAtRepositoryStep() {
  const section = await screen.findByRole('region', { name: 'Getting started' });
  await waitFor(() => expect(section).toHaveTextContent('2/4'));
  expect(within(section).getByRole('button', { name: 'Grant a repository' })).toBeInTheDocument();
  return section;
}

async function expectRepositoryTicked(section: HTMLElement) {
  await waitFor(() => expect(section).toHaveTextContent('3/4'));
  expect(within(section).getByText('Grant a repository, done')).toBeInTheDocument();
  expect(within(section).queryByRole('button', { name: 'Grant a repository' })).toBeNull();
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
  const globals = {
    id: null,
    name: 'Global',
    repo: null,
    revision: 0,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
  };
  vi.mocked(listEnvironments).mockResolvedValue({ environments: [], globals });
  // No repository yet: the box starts in a temporary workspace.
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globals);
  vi.mocked(listAgentConversations)
    .mockReset()
    .mockResolvedValue({ conversations: [], next_cursor: null });
  vi.mocked(listRepoBranches)
    .mockReset()
    .mockResolvedValue({ default: 'main', branches: ['main'] });
  vi.mocked(createGitHubRepository).mockReset();
  vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the Getting started checklist under the new-task box', () => {
  it('ticks the repository step once Create repository makes one available', async () => {
    vi.mocked(createGitHubRepository).mockResolvedValue({
      repo: 'owner/new-repo',
      web_url: 'https://github.com/owner/new-repo',
      default_branch: 'main',
      accessible: true,
    });
    newTaskPage();
    const section = await checklistAtRepositoryStep();

    fireEvent.click(await screen.findByRole('button', { name: /^Repository:/ }));
    const picker = await screen.findByRole('dialog', { name: 'Repository' });
    fireEvent.click(within(picker).getByRole('button', { name: 'Create repository' }));
    fireEvent.change(await screen.findByRole('textbox', { name: 'Repository name' }), {
      target: { value: 'new-repo' },
    });
    const dialog = screen.getByRole('dialog', { name: 'Create repository' });
    fireEvent.submit(dialog.querySelector('form')!);

    expect(
      await screen.findByRole('button', { name: 'Repository: owner/new-repo' }),
    ).toBeInTheDocument();
    await expectRepositoryTicked(section);
  });

  it('ticks the repository step when the picker’s Refresh finds one', async () => {
    // Only the box's own fresh read sees the repository granted on GitHub.
    vi.mocked(getAgentConfig).mockImplementation(async (options) =>
      config(options?.fresh ? ['owner/granted'] : []),
    );
    newTaskPage();
    const section = await checklistAtRepositoryStep();

    fireEvent.click(await screen.findByRole('button', { name: /^Repository:/ }));
    const picker = await screen.findByRole('dialog', { name: 'Repository' });
    await act(async () => {
      fireEvent.click(within(picker).getByRole('button', { name: 'Refresh' }));
    });

    expect(await within(picker).findByRole('button', { name: 'owner/granted' })).toBeVisible();
    await expectRepositoryTicked(section);
  });

  it('ticks the repository step when the owner comes back after granting one', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    newTaskPage();
    const section = await checklistAtRepositoryStep();

    // Granted on GitHub in another tab; the box reads again on the return.
    vi.mocked(getAgentConfig).mockResolvedValue(config(['owner/granted']));
    vi.setSystemTime(Date.now() + RETURN_REFRESH_MS);
    act(() => window.dispatchEvent(new Event('focus')));

    await expectRepositoryTicked(section);
  });
});
