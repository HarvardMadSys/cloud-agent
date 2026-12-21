// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig, listRepoBranches, type AgentConfigApi } from '@/lib/api/agents';
import {
  getGlobalEnvironment,
  listEnvironments,
  type EnvironmentConfig,
} from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listKeptModels } from '@/lib/api/modelConnections';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';

import { githubAccessUrl, leaveFor } from '../githubAccess';
import { keysHintStorageKey } from './keysHint';
import { TaskComposer } from './TaskComposer';

// What New task offers before anything is typed: a task box named on itself
// with an example of a task, the caret already in it where a keyboard is at
// hand, one way to connect GitHub, and new models as one line under the box
// rather than a panel above it.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/',
}));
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
vi.mock('@/lib/api/modelConnections', async (original) => ({
  ...(await original<typeof import('@/lib/api/modelConnections')>()),
  listKeptModels: vi.fn(),
}));
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

const GLOBALS: EnvironmentConfig = {
  id: null,
  name: 'Global',
  repo: null,
  revision: 3,
  variables: [],
  setup_script: '',
  start_script: '',
  verify_script: '',
  actions: [],
};

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/repository'],
    runtimes: ['claude-code'],
    ...offering(['model-a']),
    default_model: 'model-a',
    default_model_connection_id: TEST_CONNECTION,
    github_connected: true,
    github_install_url: null,
    ...overrides,
  });
}

// Nobody connected, and a deployment App to connect to.
const disconnected = () =>
  config({ repos: [], github_connected: false, github_install_url: '/settings/integrations' });

/** A device whose main pointer is fine (a mouse) or not (a touch screen). */
function pointer(fine: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((media: string) => ({
      matches: fine && media === '(pointer: fine)',
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
}

const taskBox = () => screen.findByRole('textbox', { name: 'What should the agent do?' });

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
  vi.mocked(listEnvironments).mockResolvedValue({ environments: [], globals: GLOBALS });
  vi.mocked(getGlobalEnvironment).mockResolvedValue(GLOBALS);
  vi.mocked(listKeptModels).mockResolvedValue([]);
  vi.mocked(getAgentConfig).mockResolvedValue(config());
  vi.mocked(listRepoBranches).mockResolvedValue({ default: 'main', branches: ['main'] });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

describe('the task box', () => {
  it('is named on itself in the heading’s words and shows what a task looks like', async () => {
    render(<TaskComposer />);
    const box = await taskBox();
    expect(box).toHaveAttribute('aria-label', 'What should the agent do?');
    expect(box).not.toHaveAttribute('aria-labelledby');
    expect(box).toHaveAttribute(
      'placeholder',
      'Describe a task, e.g. “Add a dark-mode toggle to the settings page”',
    );
    // The page's heading stays, and the box is named the same.
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'What should the agent do?',
    );
    // The keys hint, which the box points at, is still beside it.
    expect(box).toHaveAccessibleDescription(/Enter to run · Shift \+ Enter for a new line/);
  });

  // For someone still learning the box: gone once they have started a few
  // tasks from it in this browser, though the box is still described by it.
  it('shows its keys hint until three tasks have started from it', async () => {
    const first = render(<TaskComposer />);
    const hint = 'Enter to run · Shift + Enter for a new line';
    expect(await screen.findByText(hint)).toBeVisible();
    localStorage.setItem(keysHintStorageKey('alice'), '2');
    first.unmount();
    const second = render(<TaskComposer />);
    expect(await screen.findByText(hint)).toBeVisible();
    localStorage.setItem(keysHintStorageKey('alice'), '3');
    second.unmount();
    render(<TaskComposer />);
    const box = await taskBox();
    expect(screen.getByText(hint)).not.toBeVisible();
    expect(box).toHaveAccessibleDescription(expect.stringContaining(hint));
  });

  // A suggestion's chip under the box starts that part of the request in it.
  it('takes a suggestion’s opening words on a line of their own, with the caret after them', async () => {
    vi.mocked(getInsights).mockResolvedValue({
      avatar: { data_url: 'data:image/svg+xml,<svg></svg>', style: 'illustrated' },
      focus_areas: [],
      suggestions: [
        { id: 'reproduction', title: '', reason: '', action: '', count: 2 },
        { id: 'verification', title: '', reason: '', action: '', count: 2 },
      ],
    });
    render(<TaskComposer />);
    const box = (await taskBox()) as HTMLTextAreaElement;
    const chip = await screen.findByRole('button', { name: 'Include a failure reproduction' });
    fireEvent.click(chip);
    expect(box).toHaveValue('Steps to reproduce: ');
    expect(box).toHaveFocus();
    fireEvent.change(box, { target: { value: 'Steps to reproduce: open the page  \n\n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask for verification' }));
    expect(box).toHaveValue('Steps to reproduce: open the page\nVerify with: ');
    expect([box.selectionStart, box.selectionEnd]).toEqual([box.value.length, box.value.length]);
    // Pressed again, it adds nothing, and the caret goes back to the end.
    box.setSelectionRange(0, 0);
    fireEvent.click(screen.getByRole('button', { name: 'Ask for verification' }));
    expect(box).toHaveValue('Steps to reproduce: open the page\nVerify with: ');
    expect([box.selectionStart, box.selectionEnd]).toEqual([box.value.length, box.value.length]);
    expect(box).toHaveFocus();
  });

  it('takes the caret on arrival where a mouse is at hand', async () => {
    pointer(true);
    render(<TaskComposer />);
    const box = await taskBox();
    await waitFor(() => expect(box).toHaveFocus());
  });

  it('puts the caret after a draft it restored, so typing carries on from there', async () => {
    const first = render(<TaskComposer initialRepo="owner/repository" />);
    fireEvent.change(await taskBox(), { target: { value: 'Fix the flaky test' } });
    first.unmount();

    pointer(true);
    render(<TaskComposer initialRepo="owner/repository" />);
    const box = (await taskBox()) as HTMLTextAreaElement;
    expect(box).toHaveValue('Fix the flaky test');
    await waitFor(() => expect(box).toHaveFocus());
    expect([box.selectionStart, box.selectionEnd]).toEqual([18, 18]);
  });

  // A draft with nowhere to run asks where first, as Enter would have.
  it('leaves the caret to the repository menu a returning draft opens', async () => {
    const first = render(<TaskComposer />);
    fireEvent.change(await taskBox(), { target: { value: 'Fix the flaky test' } });
    first.unmount();

    pointer(true);
    render(<TaskComposer />);
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    await waitFor(() => expect(within(menu).getByRole('searchbox')).toHaveFocus());
    expect(await taskBox()).not.toHaveFocus();
  });

  it('leaves the caret out on a touch screen, where focus would open the keyboard over the page', async () => {
    pointer(false);
    render(<TaskComposer />);
    const box = await taskBox();
    await screen.findByRole('button', { name: /^Project:/ });
    expect(box).not.toHaveFocus();
    expect(document.body).toHaveFocus();
  });

  it('leaves focus alone when the owner reached something else first', async () => {
    pointer(true);
    render(
      <>
        <button type="button">Search</button>
        <TaskComposer />
      </>,
    );
    const search = screen.getByRole('button', { name: 'Search' });
    search.focus();
    const box = await taskBox();
    await screen.findByRole('button', { name: /^Project:/ });
    expect(box).not.toHaveFocus();
    expect(search).toHaveFocus();
  });

  // Chromium focuses a link it clicks, and the sidebar's New task link stays
  // mounted through the client-side navigation, so it still has focus when
  // the page is ready. That is how the owner arrived, not a control they
  // reached on the page.
  it('takes the caret from the sidebar link that opened New task', async () => {
    pointer(true);
    const page = (content: ReactNode) => (
      <>
        <nav>
          <a href="#new-task">New task</a>
        </nav>
        {content}
      </>
    );
    const { rerender } = render(page(<p>Archived</p>));
    const link = screen.getByRole('link', { name: 'New task' });
    link.focus();
    rerender(page(<TaskComposer />));
    const box = await taskBox();
    await waitFor(() => expect(box).toHaveFocus());
    expect(link).not.toHaveFocus();
  });

  // Arriving while GitHub is unavailable, the box is disabled. When a later
  // recheck brings it back, the owner may be reading further down: the caret
  // and the scroll that focus brings would jump the page under them.
  it('leaves the caret out when GitHub comes back after the owner arrived', async () => {
    pointer(true);
    vi.useFakeTimers();
    try {
      vi.mocked(getAgentConfig)
        .mockResolvedValueOnce(
          config({
            github_connected: false,
            github_install_url: null,
            github_load_status: 'unavailable',
          }),
        )
        .mockResolvedValue(config({ github_load_status: 'ready' }));
      await act(async () => {
        render(<TaskComposer />);
      });
      expect(screen.getByRole('textbox')).toBeDisabled();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });
      const box = screen.getByRole('textbox', { name: 'What should the agent do?' });
      expect(box).toBeEnabled();
      expect(box).not.toHaveFocus();
      expect(document.body).toHaveFocus();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('around the task box', () => {
  it('offers to connect GitHub once, in the repository menu', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected());
    render(<TaskComposer />);
    const box = await taskBox();

    const connect = { name: 'Connect GitHub to use a repository' };
    expect(screen.queryAllByRole('button', connect)).toHaveLength(0);
    expect(screen.queryAllByRole('link', connect)).toHaveLength(0);
    fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    expect(screen.getAllByRole('button', connect)).toEqual([
      within(menu).getByRole('button', connect),
    ]);
    expect(box).toBeEnabled();
  });

  // Connecting is for a repository, so the trip back asks where to run the
  // task instead of keeping the temporary workspace it was leaving.
  it('connects GitHub from the repository menu, and comes back asking where to run the task', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected());
    vi.mocked(githubAccessUrl).mockResolvedValue('https://github.test/login/oauth/authorize');
    const view = render(<TaskComposer initialRepo="owner/repository" />);
    fireEvent.change(await taskBox(), { target: { value: 'Fix the flaky test' } });

    fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(
      within(menu).getByRole('button', { name: 'Connect GitHub to use a repository' }),
    );
    // The menu closes; the page says it is on its way.
    expect(await screen.findByText('Opening GitHub…')).toHaveAttribute('role', 'status');

    // Straight to GitHub, noting where to come back to and what was written.
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://github.test/login/oauth/authorize'),
    );
    expect(githubAccessUrl).toHaveBeenCalledWith('connect');
    expect(JSON.parse(sessionStorage.getItem('agents.github.return')!).value).toBe(
      '/?repo=owner%2Frepository',
    );
    expect(JSON.parse(sessionStorage.getItem('agents.composer.draft:alice')!).value).toMatchObject({
      task: 'Fix the flaky test',
      repo: '',
    });

    view.unmount();
    vi.mocked(getAgentConfig).mockResolvedValue(config({ repos: ['owner/other'] }));
    render(<TaskComposer />);

    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    expect(within(dialog).getByRole('searchbox')).toHaveFocus();
    expect(await taskBox()).toHaveValue('Fix the flaky test');
  });

  it('counts new models in one line under the task box that opens a list of them', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ kept_models: true }));
    vi.mocked(listKeptModels).mockResolvedValue([
      {
        connection_id: 'mconn_1',
        connection_name: 'Example',
        models: ['kept-b', 'kept-c'],
        room: 14,
      },
    ]);
    render(<TaskComposer />);
    const box = await taskBox();

    const line = await screen.findByRole('button', { name: /^2 new models available/ });
    expect(line).toHaveAttribute('aria-haspopup', 'dialog');
    expect(line).toHaveAttribute('aria-expanded', 'false');
    expect(line).toHaveTextContent('2 new models available · Review');
    // Below the box and its controls, and no panel above it.
    const run = screen.getByRole('button', { name: /^Run/ });
    expect(run.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(box.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'New models are available' })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Add kept/ })).toBeNull();
  });
});

// The agent, model and reasoning level are already chosen for a newcomer, so
// the first screen says which in one chip rather than asking three questions,
// and keeps the prompt improver behind Prompt options.
describe('the run settings chip', () => {
  const chip = () => screen.getByRole('button', { name: 'Agent, model and reasoning' });

  it('says which agent, model and level run, and asks for none of them before typing', async () => {
    render(<TaskComposer />);
    await taskBox();
    await waitFor(() =>
      expect(chip()).toHaveAccessibleDescription(expect.stringMatching(/^Claude Code · model-a/)),
    );
    expect(chip()).toHaveAttribute('aria-expanded', 'false');
    for (const name of ['Agent', 'Model', 'Reasoning']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(screen.getByRole('button', { name: 'Prompt options' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.queryByRole('button', { name: 'Improve prompt' })).toBeNull();
    expect(
      screen.queryByRole('checkbox', { name: 'Ask clarification questions first' }),
    ).toBeNull();
  });

  it('opens the three controls in a panel that keeps their menus, and Escape closes one layer at a time', async () => {
    render(<TaskComposer />);
    await taskBox();
    fireEvent.click(chip());
    const panel = await screen.findByRole('dialog', { name: 'Agent, model and reasoning' });
    expect(chip()).toHaveAttribute('aria-expanded', 'true');
    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Agent' })).toHaveFocus());
    expect(within(panel).getByRole('button', { name: 'Model' })).toBeVisible();

    // The model menu opens inside the panel, so choosing in it is not a press outside.
    fireEvent.click(within(panel).getByRole('button', { name: 'Model' }));
    const menu = within(panel).getByRole('listbox', { name: 'Model' });
    fireEvent.click(within(menu).getByRole('option', { name: /^model-a/ }));
    expect(screen.queryByRole('listbox', { name: 'Model' })).toBeNull();
    expect(panel).toBeInTheDocument();

    fireEvent.click(within(panel).getByRole('button', { name: 'Model' }));
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('listbox', { name: 'Model' })).toBeNull();
    expect(screen.getByRole('dialog', { name: 'Agent, model and reasoning' })).toBeVisible();

    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Agent, model and reasoning' })).toBeNull();
    expect(chip()).toHaveFocus();
  });

  it('goes away on a press elsewhere, leaving focus where it went', async () => {
    render(<TaskComposer />);
    const box = await taskBox();
    fireEvent.click(chip());
    await screen.findByRole('dialog', { name: 'Agent, model and reasoning' });
    fireEvent.pointerDown(box);
    box.focus();
    expect(screen.queryByRole('dialog', { name: 'Agent, model and reasoning' })).toBeNull();
    expect(box).toHaveFocus();
  });

  it('opens on the Model control when Run is asked for with no model chosen', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ default_model: null, default_model_connection_id: null }),
    );
    render(<TaskComposer />);
    const box = await taskBox();
    await waitFor(() =>
      expect(chip()).toHaveAccessibleDescription(expect.stringContaining('Choose model')),
    );
    fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
    const repositories = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(within(repositories).getByRole('button', { name: 'owner/repository' }));
    await screen.findByLabelText('Branch');
    fireEvent.change(box, { target: { value: 'Fix the login bug' } });

    fireEvent.keyDown(box, { key: 'Enter' });
    const panel = await screen.findByRole('dialog', { name: 'Agent, model and reasoning' });
    await waitFor(() => expect(within(panel).getByRole('button', { name: 'Model' })).toHaveFocus());
  });
});
