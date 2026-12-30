// @vitest-environment jsdom
import { agentConfig, offering, repoBranches, TEST_CONNECTION } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createAgentJob,
  createGitHubRepository,
  getAgentConfig,
  listAgentConversations,
  listRepoBranches,
} from '@/lib/api/agents';
import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import { getInsights, type WorkInsights } from '@/lib/api/insights';
vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));
import { getUserProfile } from '@/lib/api/userProfile';
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));

import { FirstRunProvider } from './firstRun';
import { requestGitHubAccess } from '../githubReturn';
import { TaskComposer } from './TaskComposer';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
const account = vi.hoisted(() => ({ id: undefined as string | undefined }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: account.id ? { id: account.id } : null } }),
  useSignedInAccount: () => account.id,
}));
beforeAll(loadPopupParts);

beforeEach(() => {
  account.id = undefined;
  vi.mocked(getInsights).mockReset();
  vi.mocked(getInsights).mockRejectedValue(new Error('Avatar unavailable'));
  vi.mocked(getUserProfile).mockReset();
  vi.mocked(getUserProfile).mockResolvedValue({
    email: 'owner@example.com',
    first_name: '',
    last_name: '',
    image_data_url: null,
    revision: 0,
    companion: 'pikachu',
    companion_chosen: false,
    companion_data_url: 'data:image/svg+xml,<svg id="fixed"></svg>',
  });
  localStorage.clear();
});

vi.mock('next/navigation', () => ({
  useRouter: () => navigation,
  usePathname: () => '/',
}));

import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
vi.mock('@/lib/api/environments', () => ({
  listEnvironments: vi.fn(),
  getGlobalEnvironment: vi.fn(),
}));

// A temporary workspace has no repository, so its environment is the owner's
// global variables alone.
beforeEach(() => {
  vi.mocked(getGlobalEnvironment).mockReset();
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globalEnvironment({ revision: 3 }));
});

import { listSkills } from '@/lib/api/skills';
vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));

import { getMcpConnectionCapabilities, listMcpConnections } from '@/lib/api/mcp';
vi.mock('@/lib/api/mcp', () => ({
  listMcpConnections: vi.fn(),
  getMcpConnectionCapabilities: vi.fn(),
}));

vi.mock('@/lib/api/sshServers', () => ({ listSshServers: vi.fn() }));

import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn(),
}));

vi.mock('@/lib/api/agents', () => ({
  createAgentJob: vi.fn(),
  createGitHubRepository: vi.fn(),
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
  listRepoBranches: vi.fn(),
}));

// Leaving for GitHub is a real navigation; the test stands in for the browser.
import { githubAccessUrl, leaveFor } from '../githubAccess';
import { chosen } from '@/test/runSettings';

import { environmentList, globalEnvironment, savedEnvironment } from '@/test/environments';
import '@/test/composerParts';
import { loadPopupParts } from '@/test/popupParts';
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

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

function userProfile(overrides: Partial<WorkInsights> = {}): WorkInsights {
  return {
    avatar: {
      data_url: 'data:image/svg+xml,<svg></svg>',
      species: 'pikachu',
      style: 'illustrated',
    },
    suggestions: [
      {
        id: 'success-checks',
        title: 'Include success checks',
        reason: 'Recent requests could use a clearer definition of done.',
        action: 'Describe the result you expect and how to verify it.',
        count: 2,
      },
    ],
    ...overrides,
  };
}

// The composer is busy until the chosen repository's environments arrive: the
// plus menu is disabled for exactly that long, and a paste is ignored.
async function untilIdle() {
  await waitFor(() => expect(screen.getByRole('button', { name: 'Add to message' })).toBeEnabled());
}

async function openAttachMenu() {
  await untilIdle();
  fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  return screen.findByRole('menu');
}

// Given a name, waits for it: a repository the link asked for lands a render later.
function repositoryButton(shown?: string) {
  return screen.findByRole('button', { name: shown ? `Project: ${shown}` : /^Project:/ });
}

function repositoryOptions(dialog: HTMLElement) {
  return within(dialog)
    .getAllByRole('button')
    .filter((button) => button.hasAttribute('data-repository-option'))
    .map((button) => button.getAttribute('aria-label'));
}

const TEMPORARY_OPTION = 'Scratch';
const TEMPORARY_HINT = 'Start without a repository';
const DELETE_WARNING = /Download them (first|before)/;

// Nobody connected, and a deployment App to connect to.
function disconnected(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return config({
    repos: [],
    github_connected: false,
    github_install_url: '/settings/integrations',
    ...overrides,
  });
}

// Run stays disabled until the composer has its config and the repository's
// environments. A click or Enter before then sends nothing, so a test that
// sends waits for it, as a person would.
async function untilRunnable() {
  await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
}

async function runWhenReady() {
  await untilRunnable();
  fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
}

// Nothing is chosen for the owner, so every test that runs a task picks where
// first — through the control a person would use.
async function chooseRepository(name = 'owner/repository') {
  fireEvent.click(await repositoryButton());
  const dialog = await screen.findByRole('dialog', { name: 'Project' });
  fireEvent.click(within(dialog).getByRole('button', { name }));
  await screen.findByLabelText('Branch');
}

describe('TaskComposer source-control onboarding', () => {
  it('applies the repository default without showing environment controls in the composer', async () => {
    const globals = globalEnvironment({ id: 'global', revision: 2 });
    vi.mocked(listEnvironments).mockResolvedValue(
      environmentList(globals, [
        savedEnvironment({
          id: 'env',
          name: 'Development',
          repo: 'owner/repository',
          revision: 4,
          is_default: true,
        }),
      ]),
    );
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'new-job' } as AgentJobApi);
    render(<TaskComposer />);
    await chooseRepository();
    await waitFor(() => expect(listEnvironments).toHaveBeenCalledWith('owner/repository'));
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    expect(screen.queryByText('What this task will use')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
      target: { value: 'Fix tests' },
    });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Run' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        expect.objectContaining({
          environment_id: 'env',
          environment_revision: 4,
          global_revision: 2,
        }),
        { account: account.id },
      ),
    );
  });

  it('keeps the chosen environment after closing and reopening the dialog', async () => {
    vi.mocked(listEnvironments).mockResolvedValue(
      environmentList(globalEnvironment({ revision: 2 }), [
        savedEnvironment({
          id: 'env',
          name: 'Development',
          repo: 'owner/repository',
          revision: 4,
          is_default: true,
        }),
      ]),
    );
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'new-job' } as AgentJobApi);
    render(<TaskComposer />);
    await chooseRepository();
    await openAttachMenu();
    fireEvent.click(await screen.findByRole('menuitem', { name: /Environment/ }));
    const dialog = screen.getByRole('dialog', { name: 'Environment' });
    const development = await within(dialog).findByRole('radio', { name: /Development/ });
    expect(development).toBeChecked();
    expect(development).toHaveFocus();
    expect(within(dialog).queryByText('Variables for this workspace only')).toBeNull();
    fireEvent.click(within(dialog).getByRole('radio', { name: /No environment/ }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
    expect(screen.queryByRole('dialog', { name: 'Environment' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add to message' })).toHaveFocus();
    await openAttachMenu();
    const item = screen.getByRole('menuitem', { name: /Environment/ });
    expect(item).toHaveTextContent('No environment');
    fireEvent.click(item);
    expect(screen.getByRole('radio', { name: /No environment/ })).toBeChecked();
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
      target: { value: 'Fix tests' },
    });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalled());
    const request = vi.mocked(createAgentJob).mock.calls[0][0];
    expect(request).toMatchObject({ environment_id: null, global_revision: 2 });
    expect(request).not.toHaveProperty('environment_overrides');
  });

  it('runs a scratch workspace with the global variables and no task variables', async () => {
    account.id = 'alice';
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected());
    // Not answered: a new New task would read the variables again.
    vi.mocked(createAgentJob).mockReturnValue(new Promise(() => {}));
    render(<TaskComposer />);
    expect(await repositoryButton()).toHaveAccessibleName('Project: Scratch');
    await openAttachMenu();
    fireEvent.click(await screen.findByRole('menuitem', { name: /Environment/ }));
    const dialog = screen.getByRole('dialog', { name: 'Environment' });
    expect(within(dialog).getByText('Scratch')).toBeInTheDocument();
    expect(dialog).toHaveTextContent('cannot use a repository environment');
    expect(within(dialog).queryByRole('radio')).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Add variable' })).not.toBeInTheDocument();
    expect(
      within(dialog).getByRole('button', { name: 'Edit personal global variables' }),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Done' })).toHaveFocus();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
      target: { value: 'Write hello.py' },
    });
    await runWhenReady();
    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        expect.objectContaining({ repo: null, environment_id: null, global_revision: 3 }),
        { account: account.id },
      ),
    );
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('environment_overrides');
    expect(getGlobalEnvironment).toHaveBeenCalledOnce();
    expect(listEnvironments).not.toHaveBeenCalled();
  });

  it('offers repository environments after switching from a scratch workspace', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'new-job' } as AgentJobApi);
    render(<TaskComposer initialRepo=":temporary" />);
    expect(await repositoryButton('Scratch')).toBeInTheDocument();
    await openAttachMenu();
    fireEvent.click(await screen.findByRole('menuitem', { name: /Environment/ }));
    expect(screen.queryByRole('radio')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    await chooseRepository();
    await openAttachMenu();
    fireEvent.click(await screen.findByRole('menuitem', { name: /Environment/ }));
    expect(await screen.findByRole('radio', { name: /No environment/ })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'Escape' });
    fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
      target: { value: 'Fix tests' },
    });
    await runWhenReady();
    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        expect.objectContaining({
          repo: 'owner/repository',
          environment_id: null,
          global_revision: 0,
        }),
        { account: account.id },
      ),
    );
  });

  it('keeps repository switching usable after environment loading fails and can retry', async () => {
    vi.mocked(listEnvironments).mockRejectedValueOnce(new Error('Environment unavailable'));
    render(<TaskComposer />);
    await chooseRepository();
    expect(await screen.findByText(/Environments could not be loaded/)).toBeInTheDocument();
    expect(await repositoryButton()).toBeEnabled();
    fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
      target: { value: 'Fix tests' },
    });
    expect(screen.getByRole('button', { name: 'Run' })).toBeEnabled();
    vi.mocked(listEnvironments).mockResolvedValueOnce(environmentList());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Run' })).toBeEnabled());
  });
  it('submits without environment fields after an initial load failure so server defaults apply', async () => {
    vi.mocked(listEnvironments).mockRejectedValue(new Error('Environment unavailable'));
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'new-job' } as AgentJobApi);
    render(<TaskComposer />);
    await chooseRepository();
    await screen.findByText(/Environments could not be loaded/);
    fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
      target: { value: 'Fix tests' },
    });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalled());
    const request = vi.mocked(createAgentJob).mock.calls[0][0];
    expect(request).not.toHaveProperty('environment_id');
    expect(request).not.toHaveProperty('environment_revision');
    expect(request).not.toHaveProperty('global_revision');
    expect(request).not.toHaveProperty('environment_overrides');
  });
  beforeEach(() => {
    sessionStorage.clear();
    vi.mocked(githubAccessUrl).mockReset();
    vi.mocked(leaveFor).mockReset();
    vi.mocked(listEnvironments).mockReset().mockResolvedValue(environmentList());
    vi.mocked(listSkills).mockResolvedValue([]);
    vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    vi.mocked(uploadAttachment).mockReset();
    vi.mocked(deleteAttachment).mockReset();
    vi.mocked(deleteAttachment).mockResolvedValue(undefined);
    navigation.push.mockReset();
    vi.mocked(createAgentJob).mockReset();
    vi.mocked(createGitHubRepository).mockReset();
    vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
    vi.mocked(listAgentConversations).mockReset();
    vi.mocked(listRepoBranches).mockReset();
    vi.mocked(listRepoBranches).mockResolvedValue(repoBranches('dev', 'main'));
  });

  afterEach(() => cleanup());

  it('shows the avatar above the composer and user suggestions below it from one profile request', async () => {
    account.id = 'alice';
    const profile = userProfile();
    vi.mocked(getInsights).mockResolvedValueOnce(profile);
    const rendered = render(<TaskComposer />);
    const image = await screen.findByRole('img', {
      name: 'Your Pokémon companion avatar',
    });
    const heading = screen.getByRole('heading', { name: 'What shall we build?' });
    expect(image.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const box = screen.getByRole('textbox', { name: 'What shall we build?' });
    expect(box).toBeEnabled();
    const suggestions = await screen.findByRole('region', {
      name: 'Suggestions for your next request',
    });
    expect(
      box.compareDocumentPosition(suggestions) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    const chip = within(suggestions).getByRole('button', { name: profile.suggestions[0].title });
    const { reason, action } = profile.suggestions[0];
    expect(chip).toHaveAccessibleDescription(`${reason} ${action}`);
    expect(within(suggestions).queryByText('How your avatar is generated')).toBeNull();
    expect(getInsights).toHaveBeenCalledTimes(1);
    rendered.unmount();
  });

  it('removes the previous account suggestions and ignores its pending response on account changes', async () => {
    account.id = 'alice';
    const alice = userProfile();
    vi.mocked(getInsights).mockResolvedValueOnce(alice);
    const rendered = render(<TaskComposer />);
    await screen.findByText(alice.suggestions[0].title);

    let resolveBob!: (next: WorkInsights) => void;
    vi.mocked(getInsights).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveBob = resolve;
      }),
    );
    account.id = 'bob';
    rendered.rerender(<TaskComposer />);
    expect(screen.queryByText(alice.suggestions[0].title)).not.toBeInTheDocument();
    await waitFor(() => expect(getInsights).toHaveBeenCalledTimes(2));
    const bobSignal = vi.mocked(getInsights).mock.calls[1][0]!;

    const carol = userProfile({
      suggestions: [{ ...alice.suggestions[0], id: 'carol', title: 'Carol’s request guidance' }],
    });
    vi.mocked(getInsights).mockResolvedValueOnce(carol);
    account.id = 'carol';
    rendered.rerender(<TaskComposer />);
    await screen.findByText(carol.suggestions[0].title);
    expect(bobSignal.aborted).toBe(true);
    await act(async () => resolveBob(alice));
    expect(screen.queryByText(alice.suggestions[0].title)).not.toBeInTheDocument();
    expect(screen.getByText(carol.suggestions[0].title)).toBeInTheDocument();

    account.id = undefined;
    rendered.rerender(<TaskComposer />);
    expect(
      screen.queryByRole('region', { name: 'Suggestions for your next request' }),
    ).not.toBeInTheDocument();
    expect(getInsights).toHaveBeenCalledTimes(3);
  });

  it('runs a task in a temporary workspace before GitHub is connected', async () => {
    account.id = 'alice';
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected());
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);

    render(<TaskComposer />);

    expect(await repositoryButton()).toHaveAccessibleName('Project: Scratch');
    expect(screen.queryByLabelText('Branch')).not.toBeInTheDocument();
    expect(listRepoBranches).not.toHaveBeenCalled();
    expect(
      screen.queryByRole('button', { name: 'Connect GitHub to use a repository' }),
    ).not.toBeInTheDocument();
    const box = screen.getByRole('textbox', { name: 'What shall we build?' });
    expect(box).toBeEnabled();
    expect(box).toHaveAttribute('placeholder', 'Describe a task');
    expect(await repositoryButton()).toHaveAccessibleDescription(TEMPORARY_HINT);
    expect(screen.queryByText(DELETE_WARNING)).not.toBeInTheDocument();
    expect(box).not.toHaveAccessibleDescription(expect.stringMatching(DELETE_WARNING));
    fireEvent.change(box, { target: { value: 'Plot the survey results' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());

    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/ajob_1'));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(createAgentJob).toHaveBeenCalledOnce();
    const request = vi.mocked(createAgentJob).mock.calls[0][0];
    expect(request).toMatchObject({
      repo: null,
      task_prompt: 'Plot the survey results',
      environment_id: null,
      global_revision: 3,
    });
    expect(request).not.toHaveProperty('base_ref');
    expect(listEnvironments).not.toHaveBeenCalled();
  });

  it('says what a temporary workspace is on its choice, and adds no line for it', async () => {
    render(<TaskComposer />);
    fireEvent.click(await repositoryButton());
    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(within(dialog).getByRole('button', { name: TEMPORARY_OPTION }));
    await waitFor(async () =>
      expect(await repositoryButton()).toHaveAccessibleDescription(TEMPORARY_HINT),
    );
    expect(screen.queryByText(DELETE_WARNING)).not.toBeInTheDocument();

    await chooseRepository();
    expect(await repositoryButton()).not.toHaveAccessibleDescription(TEMPORARY_HINT);
  });

  it('takes a trip to GitHub asked for elsewhere on the page, draft and all', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected());
    vi.mocked(githubAccessUrl).mockResolvedValue('https://github.test/login/oauth/authorize');

    render(<TaskComposer />);
    fireEvent.change(await screen.findByRole('textbox'), {
      target: { value: 'Fix the flaky test' },
    });
    let taken = false;
    act(() => {
      taken = requestGitHubAccess('connect');
    });

    expect(taken).toBe(true);
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://github.test/login/oauth/authorize'),
    );
    expect(JSON.parse(sessionStorage.getItem('agents.composer.draft')!).value).toMatchObject({
      task: 'Fix the flaky test',
      repo: '',
    });
  });

  // Where the App is configured, choosing a repository waits for the owner's
  // own connection, allowlisted ones included, though `/config` lists them.
  it('offers no repository before GitHub is connected, allowlisted ones included', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected({ repos: ['owner/allowlisted'] }));

    render(<TaskComposer />);

    expect(await repositoryButton()).toHaveAccessibleName('Project: Scratch');
    fireEvent.click(await repositoryButton());
    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    expect(repositoryOptions(dialog)).toEqual([TEMPORARY_OPTION]);
    expect(
      within(dialog).getByRole('button', { name: 'Connect GitHub to use a repository' }),
    ).toBeInTheDocument();
  });

  function composerInApp() {
    return render(
      <FirstRunProvider userId="alice">
        <TaskComposer />
      </FirstRunProvider>,
    );
  }

  it('tells someone with no task yet what a task becomes', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({ conversations: [], next_cursor: null });

    composerInApp();

    expect(
      await screen.findByText(
        'The agent works on a copy of your repository and opens a pull request when you ask.',
      ),
    ).toBeInTheDocument();
  });

  it('asks nothing itself: the answer is the app’s', async () => {
    render(<TaskComposer />);

    expect(await screen.findByRole('heading', { name: 'What shall we build?' })).toBeVisible();
    expect(listAgentConversations).not.toHaveBeenCalled();
  });

  it('asks for repository access, not a second connection, when none came with it', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos: [], github_install_url: '/settings/integrations' }),
    );
    vi.mocked(githubAccessUrl).mockResolvedValue(
      'https://github.test/apps/agent/installations/new',
    );

    render(<TaskComposer />);

    expect(
      await screen.findByText('Give the GitHub App access to a repository'),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/^Choose which repositories the agent may work on/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Connect GitHub to use a repository' }),
    ).not.toBeInTheDocument();
    expect(await repositoryButton()).toHaveAccessibleName('Project: Scratch');
    const box = screen.getByRole('textbox');
    fireEvent.change(box, { target: { value: 'Tidy the README' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());

    fireEvent.click(screen.getByRole('button', { name: /Configure repository access/ }));
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://github.test/apps/agent/installations/new'),
    );
    expect(githubAccessUrl).toHaveBeenCalledWith('manage');
    expect(JSON.parse(sessionStorage.getItem('agents.composer.draft')!).value).toMatchObject({
      task: 'Tidy the README',
      repo: '',
    });
  });

  it.each(['onboarding', 'repository picker'] as const)(
    'creates a repository from %s while preserving the task draft',
    async (entry) => {
      vi.mocked(getAgentConfig)
        .mockResolvedValueOnce(
          config({ repos: entry === 'onboarding' ? [] : ['owner/repository'] }),
        )
        .mockResolvedValue(config({ repos: ['owner/repository', 'owner/new-repo'] }));
      vi.mocked(createGitHubRepository).mockResolvedValue({
        repo: 'owner/new-repo',
        web_url: 'https://github.com/owner/new-repo',
        accessible: true,
        default_branch: 'main',
      });
      render(<TaskComposer />);
      const task = await screen.findByRole('textbox');
      fireEvent.change(task, { target: { value: 'Build a small app' } });
      if (entry === 'repository picker') {
        fireEvent.click(await repositoryButton());
        const picker = await screen.findByRole('dialog', { name: 'Project' });
        fireEvent.click(within(picker).getByRole('button', { name: 'Create repository' }));
      } else {
        fireEvent.click(screen.getByRole('button', { name: 'Create repository' }));
      }
      await screen.findByRole('textbox', { name: 'Repository name' });
      const dialog = screen.getByRole('dialog', { name: 'Create repository' });
      fireEvent.change(within(dialog).getByRole('textbox', { name: 'Repository name' }), {
        target: { value: 'new-repo' },
      });
      fireEvent.submit(dialog.querySelector('form')!);
      expect(
        await screen.findByRole('button', { name: 'Project: owner/new-repo' }),
      ).toBeInTheDocument();
      expect(task).toHaveValue('Build a small app');
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(createGitHubRepository).toHaveBeenCalledExactlyOnceWith({
        name: 'new-repo',
        private: true,
      });
      expect(getAgentConfig).toHaveBeenLastCalledWith({ fresh: true });
      expect(createAgentJob).not.toHaveBeenCalled();
      expect(navigation.push).not.toHaveBeenCalled();
    },
  );

  it('puts the draft back after the trip to GitHub, and only once', async () => {
    sessionStorage.setItem(
      'agents.composer.draft',
      JSON.stringify({
        value: {
          task: 'Fix the flaky test',
          repo: 'owner/new',
          runtime: 'codex',
          chosenModel: 'model-b',
          chosenModelConnectionId: TEST_CONNECTION,
        },
        savedAt: Date.now(),
      }),
    );
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        repos: ['owner/new', 'owner/repository'],
        runtimes: ['claude-code', 'codex'],
        ...offering(['model-a', 'model-b']),
      }),
    );

    render(<TaskComposer />);

    expect(await screen.findByRole('button', { name: 'Project: owner/new' })).toBeInTheDocument();
    expect(screen.getByRole('textbox')).toHaveValue('Fix the flaky test');
    expect(chosen('Agent')).toHaveAccessibleName('Codex');
    expect(chosen('Model')).toHaveAccessibleName('model-b');
    expect(sessionStorage.getItem('agents.composer.draft')).toBeNull();
  });

  it('does not put back a draft from a trip long abandoned', async () => {
    sessionStorage.setItem(
      'agents.composer.draft',
      JSON.stringify({
        value: {
          task: 'Old idea',
          repo: 'owner/repository',
          runtime: '',
          chosenModel: '',
          chosenModelConnectionId: '',
        },
        savedAt: Date.now() - 31 * 60 * 1000,
      }),
    );

    render(<TaskComposer />);

    expect(await repositoryButton()).toHaveAccessibleName('Project: Select project');
    expect(screen.getByRole('textbox')).toHaveValue('');
  });

  it('runs in a temporary workspace where the deployment has no GitHub App', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(disconnected({ github_install_url: null }));

    render(<TaskComposer />);

    expect(await repositoryButton()).toHaveAccessibleName('Project: Scratch');
    expect(
      screen.queryByRole('button', { name: 'Connect GitHub to use a repository' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    const box = screen.getByRole('textbox');
    expect(box).toBeEnabled();
    fireEvent.change(box, { target: { value: 'Plot the survey results' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());

    fireEvent.click(await repositoryButton());
    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    expect(repositoryOptions(dialog)).toEqual([TEMPORARY_OPTION]);
    expect(within(dialog).queryByRole('link')).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: /GitHub|Refresh|Create/ }),
    ).not.toBeInTheDocument();
    expect(dialog).not.toHaveTextContent('A repository appears here once');
  });

  // Issue #47: the App failed to load and the service is retrying. A temporary workspace waits too:
  // the create endpoint answers 503 for every task until the App is back.
  it('says GitHub is temporarily unavailable instead of sending anyone to set it up', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        github_connected: false,
        github_install_url: null,
        github_load_status: 'unavailable',
      }),
    );

    render(<TaskComposer />);

    expect(await screen.findByText('GitHub is temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByText('Try again in a minute.')).toBeInTheDocument();
    expect(screen.queryByText('GitHub setup is not available yet')).not.toBeInTheDocument();
    expect(screen.queryByText(/Contact your administrator/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Connect GitHub to use a repository' }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('textbox')).toBeDisabled();
    expect(screen.getByRole('button', { name: /Run/ })).toBeDisabled();
  });

  it('comes back by itself once the GitHub App loads again', async () => {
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
      expect(screen.getByText('GitHub is temporarily unavailable')).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });

      expect(screen.queryByText('GitHub is temporarily unavailable')).not.toBeInTheDocument();
      expect(screen.getByRole('textbox')).toBeEnabled();
      const calls = vi.mocked(getAgentConfig).mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(90_000);
      });
      expect(getAgentConfig).toHaveBeenCalledTimes(calls);
    } finally {
      vi.useRealTimers();
    }
  });

  // The list is empty during the outage because GitHub is down, not because
  // the repository is gone, so the project link still means what it said.
  it('keeps a project link’s repository through a GitHub outage', async () => {
    vi.useFakeTimers();
    try {
      vi.mocked(getAgentConfig)
        .mockResolvedValueOnce(
          config({
            repos: [],
            github_connected: false,
            github_install_url: null,
            github_load_status: 'unavailable',
          }),
        )
        .mockResolvedValue(
          config({ repos: ['owner/repository', 'owner/requested'], github_load_status: 'ready' }),
        );
      await act(async () => {
        render(<TaskComposer initialRepo="owner/requested" />);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });

      expect(screen.getByRole('button', { name: 'Project: owner/requested' })).toBeInTheDocument();
      expect(screen.queryByText(/is not available to you/)).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps the connected composer interactive and submits its selected values', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);

    render(<TaskComposer />);

    expect(await repositoryButton()).toHaveAccessibleName('Project: Select project');
    expect(screen.queryByLabelText('Branch')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Fix the flaky test' } });
    expect(screen.getByRole('button', { name: /Run/ })).toBeDisabled();
    expect(listRepoBranches).not.toHaveBeenCalled();

    await chooseRepository();
    expect(await repositoryButton()).toHaveAccessibleName('Project: owner/repository');
    expect(screen.getByLabelText('Branch')).toHaveValue('dev');
    expect(chosen('Agent')).toHaveAccessibleName('Claude Code');
    expect(chosen('Model')).toHaveAccessibleName('model-a');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.getByRole('textbox')).not.toBeDisabled();

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Fix the flaky test' } });
    await runWhenReady();

    await waitFor(() =>
      expect(createAgentJob).toHaveBeenCalledWith(
        {
          repo: 'owner/repository',
          task_prompt: 'Fix the flaky test',
          runtime: 'claude-code',
          model: 'model-a',
          model_connection_id: TEST_CONNECTION,
          base_ref: 'dev',
          environment_id: null,
          environment_revision: 0,
          global_revision: 0,
        },
        { account: account.id },
      ),
    );
    expect(navigation.push).toHaveBeenCalledWith('/ajob_1');
  });
});
