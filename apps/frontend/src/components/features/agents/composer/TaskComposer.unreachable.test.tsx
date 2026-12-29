// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  createAgentJob,
  createGitHubRepository,
  getAgentConfig,
  listRepoBranches,
} from '@/lib/api/agents';
import type { AgentConfigApi } from '@/lib/api/agents';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { agentConfig, offering, repoBranches, TEST_CONNECTION } from '@/test/connectionConfig';
import { environmentList, globalEnvironment } from '@/test/environments';
import { expectWaiting, held, press } from '@/test/heldRequest';

import { TaskComposer } from './TaskComposer';
import '@/test/composerParts';

// New task while GitHub does not answer for all of the account's repositories.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/',
}));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
  useSignedInAccount: () => 'alice',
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

const GLOBALS = globalEnvironment({ revision: 3 });

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/a', 'owner/b'],
    runtimes: ['claude-code'],
    ...offering(['model-a']),
    default_model: 'model-a',
    default_model_connection_id: TEST_CONNECTION,
    github_connected: true,
    ...overrides,
  });
}
const UNREACHABLE = config({ repos: [], repos_incomplete: true });

const box = () => screen.findByRole('textbox', { name: 'What shall we build?' });
const project = () => screen.getByRole('button', { name: /^Project:/ });
const notice = () => screen.queryByRole('heading', { name: 'GitHub cannot be reached' });

/** The repositories the project menu offers. */
function offered() {
  fireEvent.click(project());
  const menu = screen.getByRole('dialog', { name: 'Project' });
  return [...menu.querySelectorAll('[data-repository-option]')].map((row) =>
    row.getAttribute('aria-label'),
  );
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
  vi.mocked(listEnvironments).mockResolvedValue(environmentList(GLOBALS));
  vi.mocked(getGlobalEnvironment).mockResolvedValue(GLOBALS);
  vi.mocked(listRepoBranches).mockResolvedValue(repoBranches('main'));
  vi.mocked(getAgentConfig).mockResolvedValue(UNREACHABLE);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('New task while an organization withholds repositories', () => {
  it('sends the user to the reason instead of calling it an outage', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: [], repos_incomplete: true, repos_withheld: true }),
    );
    render(<TaskComposer />);
    const heading = 'GitHub withholds your repositories';
    expect(await screen.findByRole('heading', { name: heading })).toBeVisible();
    expect(screen.getByRole('link', { name: 'See why' })).toHaveAttribute(
      'href',
      '/settings/integrations',
    );
    expect(notice()).toBeNull();
    // The user's own account may have repositories, or get its first one.
    expect(screen.getByRole('button', { name: 'Configure repository access' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Create repository' })).toBeVisible();
    // Settled, as for any user without a repository.
    expect(project()).toHaveAccessibleName('Project: Scratch');
  });

  it('drops the repositories and the choice of before that the answer lacks', async () => {
    vi.mocked(getAgentConfig).mockResolvedValueOnce(config());
    const first = render(<TaskComposer />);
    await box();
    fireEvent.click(project());
    await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(screen.getByRole('button', { name: 'owner/b' }));
    first.unmount();

    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: ['owner/a'], repos_incomplete: true, repos_withheld: true }),
    );
    render(<TaskComposer />);
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: Select project'));
    fireEvent.click(project());
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    expect(menu).not.toHaveTextContent('owner/b');
    expect(menu).toHaveTextContent('owner/a');
  });

  it('says it in the list of the repositories there are', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos_incomplete: true, repos_withheld: true }),
    );
    render(<TaskComposer />);
    await box();
    fireEvent.click(project());
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    expect(menu.querySelectorAll('[data-repository-option]')).toHaveLength(3);
    expect(menu).toHaveTextContent('Some of your repositories are withheld on GitHub.');
    expect(screen.queryByRole('heading', { name: /GitHub/ })).toBeNull();

    // The user has signed in to the organization, so the service's kept answer is not good enough.
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(getAgentConfig).toHaveBeenLastCalledWith({ retry: true }));
    await waitFor(() => expect(menu).not.toHaveTextContent('withheld on GitHub'));
  });

  it('waits for the next list while it shows the last one', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      vi.mocked(getAgentConfig).mockResolvedValue(
        config({ repos: [], repos_incomplete: true, repos_withheld: true, repos_reading: true }),
      );
      render(<TaskComposer />);
      const heading = { name: 'GitHub withholds your repositories' };
      expect(await screen.findByRole('heading', heading)).toBeVisible();
      vi.mocked(getAgentConfig).mockResolvedValue(config());
      await act(async () => vi.advanceTimersByTimeAsync(3_000));
      await waitFor(() => expect(screen.queryByRole('heading', heading)).toBeNull());
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('New task while GitHub cannot be reached', () => {
  it('says so, and asks for a project instead of taking the temporary workspace', async () => {
    render(<TaskComposer />);
    fireEvent.change(await box(), { target: { value: 'Fix the flaky test' } });
    expect(await screen.findByRole('heading', { name: 'GitHub cannot be reached' })).toBeVisible();
    expect(screen.queryByText('Give the GitHub App access to a repository')).toBeNull();
    expect(project()).toHaveAccessibleName('Project: Select project');
    expect(screen.queryByRole('button', { name: 'Run' })).toBeDisabled();
    fireEvent.keyDown(await box(), { key: 'Enter' });
    expect(await screen.findByRole('dialog', { name: 'Project' })).toHaveTextContent(
      'Some of your repositories may be missing.',
    );
    expect(createAgentJob).not.toHaveBeenCalled();
  });

  it('keeps the project a link asked for, and the task goes to it', async () => {
    render(<TaskComposer initialRepo="owner/a" />);
    fireEvent.change(await box(), { target: { value: 'Fix the flaky test' } });
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: owner/a'));
    const run = screen.getByRole('button', { name: 'Run' });
    await waitFor(() => expect(run).toBeEnabled());
    vi.mocked(createAgentJob).mockReturnValue(new Promise(() => {}));
    fireEvent.click(run);
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ repo: 'owner/a' });
  });

  it('keeps the project and the list of before when a later answer lacks them', async () => {
    vi.mocked(getAgentConfig).mockResolvedValueOnce(config());
    const first = render(<TaskComposer />);
    await box();
    expect(offered()).toEqual(['Scratch', 'owner/a', 'owner/b']);
    fireEvent.click(screen.getByRole('button', { name: 'owner/b' }));
    expect(notice()).toBeNull();
    first.unmount();

    const second = render(<TaskComposer />);
    await waitFor(() => expect(notice()).toBeInTheDocument());
    expect(project()).toHaveAccessibleName('Project: owner/b');
    expect(offered()).toEqual(['Scratch', 'owner/a', 'owner/b']);
    second.unmount();

    // Nor is the shorter list what the next page starts from.
    vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
    render(<TaskComposer />);
    await box();
    expect(project()).toHaveAccessibleName('Project: owner/b');
    expect(offered()).toEqual(['Scratch', 'owner/a', 'owner/b']);
  });

  it('retries on request, and settles the link once GitHub answers', async () => {
    render(<TaskComposer initialRepo="owner/gone" />);
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: owner/gone'));
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(notice()).toBeNull());
    expect(getAgentConfig).toHaveBeenLastCalledWith({ retry: true });
    expect(project()).toHaveAccessibleName('Project: Select project');
    expect(screen.getByText(/^owner\/gone is not available to you/)).toBeVisible();
  });

  it('reads again as soon as the owner returns to the tab', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      render(<TaskComposer />);
      await waitFor(() => expect(notice()).toBeInTheDocument());
      vi.mocked(getAgentConfig).mockResolvedValue(config());
      vi.setSystemTime(Date.now() + 3_000);
      await act(async () => window.dispatchEvent(new Event('focus')));
      await waitFor(() => expect(notice()).toBeNull());
    } finally {
      vi.useRealTimers();
    }
  });

  it('gives the focus to the task when a Retry that worked goes', async () => {
    render(<TaskComposer />);
    const retry = await screen.findByRole('button', { name: 'Retry' });
    const read = held<AgentConfigApi>();
    vi.mocked(getAgentConfig).mockReturnValue(read.promise);
    press(retry);
    expectWaiting(retry);
    expect(retry).toHaveAttribute('aria-busy', 'true');
    await read.answer(config());
    await waitFor(() => expect(notice()).toBeNull());
    expect(await box()).toHaveFocus();
  });

  it('gives the focus to the task when a Retry finds that the App has no repository', async () => {
    render(<TaskComposer />);
    const retry = await screen.findByRole('button', { name: 'Retry' });
    vi.mocked(getAgentConfig).mockResolvedValue(config({ repos: [] }));
    retry.focus();
    fireEvent.click(retry);
    expect(
      await screen.findByRole('button', { name: 'Configure repository access' }),
    ).not.toHaveFocus();
    expect(await box()).toHaveFocus();
    // GitHub is still being asked for the list, and a fresh read would begin that again.
    expect(getAgentConfig).toHaveBeenLastCalledWith({ retry: true });
  });

  it('keeps the known list when a repository was created meanwhile', async () => {
    vi.mocked(getAgentConfig).mockResolvedValueOnce(config());
    render(<TaskComposer />);
    await box();
    fireEvent.click(project());
    fireEvent.click(await screen.findByRole('button', { name: 'Create repository' }));
    vi.mocked(createGitHubRepository).mockResolvedValue({
      repo: 'owner/new',
      web_url: 'https://github.com/owner/new',
      accessible: true,
      default_branch: 'main',
    });
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: ['owner/new'], repos_incomplete: true }),
    );
    fireEvent.change(await screen.findByRole('textbox', { name: 'Repository name' }), {
      target: { value: 'new' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create repository' }));
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: owner/new'));
    expect(offered()).toEqual(['Scratch', 'owner/a', 'owner/b', 'owner/new']);
  });

  it('says so in Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <TaskComposer />
      </LocaleProvider>,
    );
    const title = await screen.findByRole('heading', { name: '无法连接 GitHub' });
    const status = title.closest<HTMLElement>('[role="status"]')!;
    expect(status).toHaveTextContent('你的部分仓库可能没有列出。');
    expect(within(status).getByRole('button', { name: '重试' })).toBeEnabled();
  });
});

describe('New task while GitHub is still listing the repositories', () => {
  const READING = config({ repos: [], repos_incomplete: true, repos_reading: true });
  const reading = () =>
    screen.queryByRole('heading', { name: 'Reading your repositories from GitHub' });
  const recheck = () => act(async () => vi.advanceTimersByTimeAsync(3_000));

  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  it('says so without a warning, and looks again until it has them all', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(READING);
    render(<TaskComposer />);
    await waitFor(() => expect(reading()).toBeInTheDocument());
    expect(notice()).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
    expect(project()).toHaveAccessibleName('Project: Select project');

    await recheck();
    expect(getAgentConfig).toHaveBeenCalledTimes(2);
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    await recheck();
    await waitFor(() => expect(reading()).toBeNull());
    expect(offered()).toEqual(['Scratch', 'owner/a', 'owner/b']);
    await recheck();
    await recheck();
    expect(getAgentConfig).toHaveBeenCalledTimes(3);
  });

  it('stops looking once GitHub has failed', async () => {
    vi.mocked(getAgentConfig).mockResolvedValueOnce(READING);
    render(<TaskComposer />);
    await waitFor(() => expect(reading()).toBeInTheDocument());
    await recheck();
    await waitFor(() => expect(notice()).toBeInTheDocument());
    await recheck();
    expect(getAgentConfig).toHaveBeenCalledTimes(2);
  });

  it('shows the last list meanwhile, and a task can start during a read', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue({ ...READING, repos: ['owner/a'] });
    render(<TaskComposer initialRepo="owner/a" />);
    fireEvent.change(await box(), { target: { value: 'Fix the flaky test' } });
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: owner/a'));
    expect(reading()).toBeNull();
    expect(offered()).toEqual(['Scratch', 'owner/a']);
    expect(screen.getByRole('dialog', { name: 'Project' })).toHaveTextContent(
      'Still reading your repositories…',
    );
    vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
    await recheck();
    expect(getAgentConfig).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Run' })).toBeEnabled());
  });
});

describe('New task after its choices could not be loaded', () => {
  const recheck = () => act(async () => vi.advanceTimersByTimeAsync(3_000));
  const failed = () => screen.queryByText('The service is down.');

  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  /** Reads that fail behind a list still being read, until the page says so. */
  async function loseTheService() {
    vi.mocked(getAgentConfig).mockRejectedValue(new Error('The service is down.'));
    for (let read = 0; read < 3; read += 1) await recheck();
    await waitFor(() => expect(failed()).toBeInTheDocument());
  }

  it('says so no longer once a return to the tab has loaded them', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos_incomplete: true, repos_reading: true }),
    );
    render(<TaskComposer />);
    await waitFor(() => expect(project()).toBeEnabled());
    await loseTheService();
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    await act(async () => window.dispatchEvent(new Event('focus')));
    await waitFor(() => expect(failed()).toBeNull());
    expect(offered()).toEqual(['Scratch', 'owner/a', 'owner/b']);
  });

  it('keeps what sending the task said, through a failed load and Retry', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos_incomplete: true, repos_reading: true }),
    );
    vi.mocked(createAgentJob).mockRejectedValue(new Error('No sandbox is free.'));
    render(<TaskComposer initialRepo="owner/a" />);
    fireEvent.change(await box(), { target: { value: 'Fix the flaky test' } });
    const run = screen.getByRole('button', { name: 'Run' });
    await waitFor(() => expect(run).toBeEnabled());
    fireEvent.click(run);
    expect(await screen.findByText('No sandbox is free.')).toBeInTheDocument();
    await recheck();
    expect(screen.getByText('No sandbox is free.')).toBeInTheDocument();

    await loseTheService();
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(failed()).toBeNull());
    expect(screen.getByText('No sandbox is free.')).toBeInTheDocument();
  });
});

describe('New task for a repository that has to go', () => {
  const DISCONNECTED = config({ repos: [], github_connected: false });
  const EMPTY = config({ repos: [] });
  const UNLOADED = config({
    repos: [],
    github_connected: false,
    github_load_status: 'unavailable',
  });

  /** Reads the config again, as a return to the tab does. */
  async function returnTo(answer: AgentConfigApi) {
    const reads = vi.mocked(getAgentConfig).mock.calls.length;
    vi.mocked(getAgentConfig).mockResolvedValue(answer);
    vi.setSystemTime(Date.now() + 60_000);
    await act(async () => window.dispatchEvent(new Event('focus')));
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalledTimes(reads + 1));
  }

  async function enterRunsNothing() {
    fireEvent.change(await box(), { target: { value: 'Fix the flaky test' } });
    fireEvent.keyDown(await box(), { key: 'Enter' });
    expect(await screen.findByRole('dialog', { name: 'Project' })).toBeVisible();
    expect(createAgentJob).not.toHaveBeenCalled();
  }

  beforeEach(() => vi.useFakeTimers({ toFake: ['Date'] }));
  afterEach(() => vi.useRealTimers());

  it.each([
    ['GitHub is disconnected', DISCONNECTED],
    ['GitHub gives the App none', EMPTY],
  ])('leaves the choice empty when %s', async (_, answer) => {
    render(<TaskComposer initialRepo="owner/a" />);
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: owner/a'));
    await returnTo(answer);
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: Select project'));
    // A second answer has no choice to drop, and must not take that for none ever made.
    await returnTo({ ...answer });
    expect(project()).toHaveAccessibleName('Project: Select project');
    await enterRunsNothing();
  });

  it('leaves it empty on every later visit, until the owner chooses', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    const chosen = render(<TaskComposer />);
    await box();
    offered();
    fireEvent.click(screen.getByRole('button', { name: 'owner/a' }));
    chosen.unmount();

    for (const answer of [DISCONNECTED, DISCONNECTED, EMPTY, EMPTY]) {
      const reads = vi.mocked(getAgentConfig).mock.calls.length;
      vi.mocked(getAgentConfig).mockResolvedValue({ ...answer });
      const visit = render(<TaskComposer />);
      await waitFor(() => expect(getAgentConfig).toHaveBeenCalledTimes(reads + 1));
      await waitFor(() => expect(project()).toHaveAccessibleName('Project: Select project'));
      await enterRunsNothing();
      visit.unmount();
    }

    const last = render(<TaskComposer />);
    await box();
    offered();
    fireEvent.click(screen.getByRole('button', { name: 'Scratch' }));
    last.unmount();
    render(<TaskComposer />);
    await box();
    expect(project()).toHaveAccessibleName('Project: Scratch');
  });

  it('does not take the temporary workspace for a link that GitHub’s first answer lacks', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(EMPTY);
    render(<TaskComposer initialRepo="owner/a" />);
    await box();
    expect(project()).toHaveAccessibleName('Project: Select project');
    await enterRunsNothing();
  });

  it.each([
    ['the chosen repository', 'owner/a', 'owner/a'],
    ['an empty choice', undefined, 'Select project'],
  ])('keeps %s over a GitHub App that did not load for a while', async (_, initialRepo, shown) => {
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    render(<TaskComposer initialRepo={initialRepo} />);
    await waitFor(() => expect(project()).toHaveAccessibleName(`Project: ${shown}`));
    await returnTo(UNLOADED);
    await screen.findByText('GitHub is temporarily unavailable');
    await returnTo(config());
    await waitFor(() => expect(screen.queryByText('GitHub is temporarily unavailable')).toBeNull());
    expect(project()).toHaveAccessibleName(`Project: ${shown}`);
  });

  it('still starts on the temporary workspace when no repository was ever asked for', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(EMPTY);
    render(<TaskComposer />);
    await box();
    expect(project()).toHaveAccessibleName('Project: Scratch');
  });
});
