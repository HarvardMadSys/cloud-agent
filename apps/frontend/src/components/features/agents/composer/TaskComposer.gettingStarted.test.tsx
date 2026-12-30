// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  createAgentJob,
  getAgentConfig,
  listAgentConversations,
  listRepoBranches,
} from '@/lib/api/agents';
import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { MODEL_CONNECTIONS_CHANGED } from '@/lib/api/modelConnectionEvents';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';

import { githubAccessUrl, leaveFor } from '../githubAccess';
import { peekComposerDraft } from '../githubReturn';
import { GettingStarted } from '../sidebar/GettingStarted';
import { FirstRunProvider } from './firstRun';
import { TaskComposer } from './TaskComposer';
import { RETURN_REFRESH_MS } from './useComposerConfig';
import { environmentList, globalEnvironment } from '@/test/environments';
import '@/test/composerParts';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => navigation, usePathname: () => '/' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'alice' } } }),
  useSignedInAccount: () => 'alice',
}));
vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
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

/** A newcomer with a model, who has not connected GitHub. */
function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    runtimes: ['claude-code'],
    ...offering(['model-a']),
    default_model: 'model-a',
    default_model_connection_id: TEST_CONNECTION,
    github_install_url: '/settings/integrations',
    ...overrides,
  });
}

const connected = (repos: string[]) => config({ github_connected: true, repos });

function newTaskPage() {
  return render(
    <FirstRunProvider userId="alice">
      <TaskComposer />
      <aside aria-label="Sidebar">
        <GettingStarted />
      </aside>
    </FirstRunProvider>,
  );
}

const guide = (name: string | RegExp = /^Try one/) => screen.findByRole('region', { name });
const example = (name: string) => screen.getByRole('button', { name });
const box = () =>
  screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'What shall we build?' });
const run = () => screen.getByRole('button', { name: /^Run/ });
const project = (name: string) => screen.findByRole('button', { name: `Project: ${name}` });
const names = (section: HTMLElement) =>
  within(within(section).getByRole('list'))
    .getAllByRole('button')
    .map((button) => button.textContent);

const SCRATCH = ['Make a Snake game', 'Chart a year of sales', 'Find duplicate files'];
const REPOSITORY = ['Explain this project', 'Look for a bug', 'Add a missing test'];

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  navigation.push.mockReset();
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
  const globals = globalEnvironment();
  vi.mocked(listEnvironments).mockResolvedValue(environmentList(globals));
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globals);
  vi.mocked(listAgentConversations)
    .mockReset()
    .mockResolvedValue({ conversations: [], next_cursor: null });
  vi.mocked(listRepoBranches)
    .mockReset()
    .mockResolvedValue({ default: 'main', branches: ['main'], truncated: false });
  vi.mocked(createAgentJob).mockReset();
  vi.mocked(githubAccessUrl).mockReset();
  vi.mocked(leaveFor).mockReset();
  vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the examples under New task’s box on a first visit', () => {
  it('put a task that runs in Scratch in the box, for the reader to run', async () => {
    newTaskPage();
    const section = await guide('Try one in Scratch, an empty workspace');
    expect(names(section)).toEqual(SCRATCH);
    expect(await project('Scratch')).toBeInTheDocument();
    expect(box()).toHaveValue('');

    fireEvent.click(example('Chart a year of sales'));

    expect(box().value).toMatch(/^Make up monthly sales for one year/);
    expect(box()).toHaveFocus();
    expect(box().selectionStart).toBe(box().value.length);
    expect(within(section).getByRole('status')).toHaveTextContent('Press Run to start it.');
    await waitFor(() => expect(run()).toBeEnabled());
    expect(createAgentJob).not.toHaveBeenCalled();
  });

  it('take each other’s place, and stand after what the reader wrote', async () => {
    newTaskPage();
    await guide();
    fireEvent.click(example('Make a Snake game'));
    fireEvent.click(example('Find duplicate files'));
    expect(box().value).toMatch(/^Write a Python script/);
    expect(box().value).not.toContain('Snake');

    fireEvent.change(box(), { target: { value: 'My own words' } });
    fireEvent.click(example('Make a Snake game'));
    expect(box().value).toMatch(/^My own words\nMake a Snake game/);
  });

  it('leave a touch screen’s keyboard closed, which would lie over Run', async () => {
    const matchMedia = vi.fn((query: string) => ({
      matches: query === '(pointer: coarse)',
      media: query,
      addEventListener() {},
      removeEventListener() {},
    }));
    vi.stubGlobal('matchMedia', matchMedia);
    Element.prototype.scrollIntoView = vi.fn();
    newTaskPage();
    await guide();
    const before = document.activeElement;
    fireEvent.click(example('Make a Snake game'));
    expect(box().value).toMatch(/^Make a Snake game/);
    expect(document.activeElement).toBe(before);
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
  });

  it('name the only repository, and choose it with the example', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(connected(['owner/only']));
    newTaskPage();
    const section = await guide('Try one on owner/only');
    expect(names(section)).toEqual(REPOSITORY);
    // Nothing is chosen for a task the reader writes.
    expect(await project('Select project')).toBeInTheDocument();

    fireEvent.click(example('Explain this project'));

    expect(await project('owner/only')).toBeInTheDocument();
    expect(box().value).toMatch(/Do not change any files\.$/);
    expect(createAgentJob).not.toHaveBeenCalled();
  });

  it('ask which of several repositories, and go on in the box', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(connected(['owner/one', 'owner/two']));
    newTaskPage();
    await guide('Try one on your code');
    fireEvent.click(example('Look for a bug'));

    const picker = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(await within(picker).findByRole('button', { name: 'owner/two' }));

    expect(await guide('Try one on owner/two')).toBeInTheDocument();
    expect(box().value).toMatch(/^Look for one likely bug/);
    expect(box()).toHaveFocus();
  });

  it('suit Scratch once it is chosen in place of a repository', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(connected(['owner/only']));
    newTaskPage();
    await guide('Try one on owner/only');
    fireEvent.click(await project('Select project'));
    const picker = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(await within(picker).findByRole('button', { name: /^Scratch/ }));
    expect(names(await guide('Try one in Scratch, an empty workspace'))).toEqual(SCRATCH);
  });

  it('follow a repository granted on GitHub when the reader comes back', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.mocked(getAgentConfig).mockResolvedValue(connected([]));
    newTaskPage();
    await guide('Try one in Scratch, an empty workspace');

    vi.mocked(getAgentConfig).mockResolvedValue(connected(['owner/granted']));
    vi.setSystemTime(Date.now() + RETURN_REFRESH_MS);
    act(() => window.dispatchEvent(new Event('focus')));
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalledTimes(3));

    // Scratch, chosen while nothing else was on offer, stays the choice.
    expect(names(await guide())).toEqual(SCRATCH);
  });
});

describe('what the first visit asks for', () => {
  const sidebarRow = () =>
    within(screen.getByRole('complementary', { name: 'Sidebar' })).queryByRole('region');
  const github = { name: 'Connect GitHub to use your code' };

  it('is one thing at a time: GitHub is an offer under the examples, and nowhere else', async () => {
    newTaskPage();
    await guide();
    const offer = screen.getByRole('button', { ...github, expanded: false });
    expect(sidebarRow()).toBeNull();

    fireEvent.click(offer);
    expect(screen.getByRole('button', { name: 'Continue to GitHub' })).toHaveAccessibleDescription(
      'Authorize Cloud Agent on GitHub so that agents can push branches and open pull requests as you, only in the repository each task works on.',
    );
    expect(leaveFor).not.toHaveBeenCalled();
  });

  it('goes to GitHub from the box, which keeps the draft', async () => {
    vi.mocked(githubAccessUrl).mockResolvedValue('https://github.test/authorize');
    newTaskPage();
    await guide();
    fireEvent.click(example('Make a Snake game'));
    fireEvent.click(screen.getByRole('button', github));
    fireEvent.click(screen.getByRole('button', { name: 'Continue to GitHub' }));
    await waitFor(() => expect(leaveFor).toHaveBeenCalledWith('https://github.test/authorize'));
    expect(githubAccessUrl).toHaveBeenCalledWith('connect');
    expect(peekComposerDraft('alice')?.task).toMatch(/^Make a Snake game/);
  });

  it('is the repositories alone, over the box, once GitHub is connected', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(connected([]));
    newTaskPage();
    await guide('Try one in Scratch, an empty workspace');
    expect(await screen.findByText('Give the GitHub App access to a repository')).toBeVisible();
    expect(screen.queryByRole('button', github)).toBeNull();
    expect(sidebarRow()).toBeNull();
  });

  it('is the model alone while nothing can run, and the examples once it can', async () => {
    const missing = { model_connection_required: true, model_connections: [], default_model: null };
    vi.mocked(getAgentConfig).mockResolvedValue(config(missing));
    newTaskPage();
    expect(await screen.findByText('Connect your model to start a task')).toBeVisible();
    expect(await screen.findByText('You need an API key from a model provider.')).toBeVisible();
    expect(screen.queryByRole('region', { name: /^Try one/ })).toBeNull();
    expect(sidebarRow()).toBeNull();

    vi.mocked(getAgentConfig).mockResolvedValue(config());
    act(() => void window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED)));
    expect(await guide()).toBeInTheDocument();
    expect(screen.queryByText('Connect your model to start a task')).toBeNull();
  });

  it('is nothing of GitHub where the deployment has none', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ github_install_url: null }));
    newTaskPage();
    expect(names(await guide())).toEqual(SCRATCH);
    expect(screen.queryByRole('button', github)).toBeNull();
  });

  it('is nothing while the service cannot start a task', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ github_load_status: 'unavailable' }));
    newTaskPage();
    await waitFor(() => expect(box()).toBeDisabled());
    expect(screen.queryByRole('region', { name: /^Try one/ })).toBeNull();
    expect(sidebarRow()).toBeNull();
  });
});

describe('Skip', () => {
  it('puts the guide away, also from the keyboard, and Undo brings it back', async () => {
    const view = newTaskPage();
    const skip = within(await guide()).getByRole('button', { name: 'Skip' });
    skip.focus();
    // A press from the keyboard carries no click count.
    fireEvent.click(skip, { detail: 0 });
    expect(screen.queryByRole('region', { name: /^Try one/ })).toBeNull();
    const undo = screen.getByRole('button', { name: 'Undo' });
    expect(undo).toHaveFocus();
    expect(screen.getByText('Hidden. Bring it back in Settings.')).toBeVisible();

    fireEvent.click(undo, { detail: 0 });
    const again = within(await guide()).getByRole('button', { name: 'Skip' });
    expect(again).toHaveFocus();

    fireEvent.click(again, { detail: 1 });
    view.unmount();
    newTaskPage();
    await waitFor(() => expect(run()).toBeInTheDocument());
    expect(screen.queryByRole('region', { name: /^Try one/ })).toBeNull();
  });
});

it('shows none of it to somebody with a task', async () => {
  vi.mocked(listAgentConversations).mockResolvedValue({
    conversations: [
      {
        job: { id: 'ajob_1', thread_id: 'ajob_1' } as AgentJobApi,
        title: 'Earlier task',
        archived: true,
        last_activity_at: null,
      },
    ],
    next_cursor: null,
  });
  newTaskPage();
  // The next step has its row in the sidebar.
  const sidebar = screen.getByRole('complementary', { name: 'Sidebar' });
  expect(await within(sidebar).findByRole('button', { name: 'Connect GitHub' })).toBeVisible();
  expect(screen.queryByRole('region', { name: /^Try one/ })).toBeNull();
  expect(screen.queryByText('An agent does it for you, in the cloud.')).toBeNull();
});

describe('in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  it('names the examples and writes the task', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <FirstRunProvider userId="alice">
          <TaskComposer />
        </FirstRunProvider>
      </LocaleProvider>,
    );
    await guide('在空白项目里试一个');
    fireEvent.click(example('画一年的销售图表'));
    expect(screen.getByRole<HTMLTextAreaElement>('textbox').value).toMatch(/^编一份全年每月/);
    fireEvent.click(screen.getByRole('button', { name: '连接 GitHub，使用你的代码' }));
    expect(screen.getByRole('button', { name: '前往 GitHub' })).toHaveAccessibleDescription(
      '在 GitHub 上授权 Cloud Agent 后，Agent 可以以你的身份推送分支、开 PR，且只限每个任务所在的仓库。',
    );
  });
});
