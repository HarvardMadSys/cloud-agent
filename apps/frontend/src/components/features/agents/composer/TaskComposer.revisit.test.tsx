// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// A second New task page in one visit: it opens from the account's last answers, and the reads
// behind them change nothing the reader has typed or chosen.

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Profiler } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearAccountResources } from '@/components/features/profile/accountResource';
import {
  createAgentJob,
  getAgentConfig,
  listRepoBranches,
  type AgentConfigApi,
  type AgentJobApi,
  type RepoBranchesApi,
} from '@/lib/api/agents';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig, offering, TEST_CONNECTION, undeclaredEfforts } from '@/test/connectionConfig';
import { deferred } from '@/test/deferred';
import { chooseIn } from '@/test/runSettings';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';

import { githubAccessUrl, leaveFor } from '../githubAccess';
import { requestGitHubAccess } from '../githubReturn';
import { carryIntoNewTask } from './newTaskDraft';
import { TaskComposer } from './TaskComposer';
import { composerDraftStorageKey } from './useComposerDraft';
import { environmentList, globalEnvironment } from '@/test/environments';
import '@/test/composerParts';
import { loadPopupParts } from '@/test/popupParts';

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
    ...offering(['model-a', 'model-b']),
    default_model: 'model-a',
    default_model_connection_id: TEST_CONNECTION,
    github_connected: true,
    github_install_url: null,
    ...overrides,
  });
}

const box = () => screen.getByRole('textbox', { name: 'What shall we build?' });
const project = () => screen.getByRole('button', { name: /^Project:/ });
const settings = () => screen.getByRole('button', { name: 'Agent, model and reasoning' });

/** Opens New task once, leaves it, and opens it again while its `/config` read is unanswered. */
async function revisit({ initialRepo }: { initialRepo?: string } = {}) {
  const first = render(<TaskComposer />);
  await screen.findByRole('textbox', { name: 'What shall we build?' });
  first.unmount();
  const now = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig).mockReturnValue(now.promise);
  render(<TaskComposer initialRepo={initialRepo} />);
  return { answer: (value: AgentConfigApi) => act(async () => now.resolve(value)), now };
}

beforeAll(loadPopupParts);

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
  vi.mocked(getAgentConfig).mockResolvedValue(config());
  vi.mocked(listRepoBranches).mockResolvedValue({
    default: 'main',
    branches: ['main'],
    truncated: false,
  });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('a second New task page', () => {
  it('opens with its controls while the reads behind it are unanswered', async () => {
    await revisit();
    expect(box()).toBeEnabled();
    expect(project()).toBeInTheDocument();
    expect(settings()).toHaveAccessibleDescription(expect.stringContaining('model-a'));
  });

  it('keeps what was typed and chosen when the answer lands, and holds Run until then', async () => {
    const { answer } = await revisit({ initialRepo: 'owner/a' });
    fireEvent.change(box(), { target: { value: 'Fix the flaky test' } });
    fireEvent.click(project());
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(within(menu).getByRole('button', { name: 'owner/b' }));
    const run = screen.getByRole('button', { name: 'Run' });
    expect(run).toBeDisabled();

    await answer(config({ repos: ['owner/a', 'owner/b', 'owner/c'] }));
    expect(box()).toHaveValue('Fix the flaky test');
    expect(project()).toHaveAccessibleName(/b$/);
    await waitFor(() => expect(run).toBeEnabled());
  });

  it('does not go back to the link’s project when the one picked instead is gone', async () => {
    const { answer } = await revisit({ initialRepo: 'owner/a' });
    fireEvent.click(project());
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(within(menu).getByRole('button', { name: 'owner/b' }));

    await answer(config({ repos: ['owner/a'] }));
    expect(project()).toHaveAccessibleName('Project: Select project');
  });

  it('keeps the branch picked from the last answer when the read behind it fails', async () => {
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'main',
      branches: ['main', 'dev'],
      truncated: false,
    });
    const { now } = await revisit({ initialRepo: 'owner/a' });
    const branch = () => screen.findByRole('button', { name: 'Branch' });
    await waitFor(async () => expect(await branch()).toHaveTextContent('main'));
    fireEvent.click(await branch());
    fireEvent.click(await screen.findByRole('option', { name: 'dev' }));
    expect(await branch()).toHaveTextContent('dev');

    await act(async () => now.reject(new Error('unavailable')));
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    await waitFor(async () => expect(await branch()).toHaveTextContent('dev'));
  });

  it('does not make a draft of the workspace it only shows until the answer', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ repos: [] }));
    const open = () => render(<TaskComposer />);
    const first = open();
    await screen.findByRole('textbox', { name: 'What shall we build?' });
    first.unmount();
    localStorage.clear();

    // The last answer has no project. The reader types and leaves before the next one comes.
    vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
    const second = open();
    expect(project()).toHaveAccessibleName(/Scratch/);
    fireEvent.change(box(), { target: { value: 'Fix the flaky test' } });
    second.unmount();

    vi.mocked(getAgentConfig).mockResolvedValue(config());
    open();
    await waitFor(() => expect(project()).toHaveAccessibleName('Project: Select project'));
    expect(box()).toHaveValue('Fix the flaky test');
  });

  it('moves to the default model of now, which the last answer could not know', async () => {
    const { answer } = await revisit();
    await answer(config({ default_model: 'model-b' }));
    expect(settings()).toHaveAccessibleDescription(expect.stringContaining('model-b'));
  });

  it('says that no model is chosen only once the answer says so', async () => {
    const none = config({ default_model: null, default_model_connection_id: null });
    vi.mocked(getAgentConfig).mockResolvedValue(none);
    const { answer } = await revisit();
    expect(settings()).toHaveAccessibleDescription(expect.stringContaining('Choose model'));
    expect(screen.queryByText('No model is chosen yet.')).not.toBeInTheDocument();
    await answer(none);
    expect(screen.getByText('No model is chosen yet.')).toBeInTheDocument();
  });

  describe('with a model only Codex runs beside one only Claude Code does', () => {
    const [connection] = offering(['model-a', 'model-b']).model_connections;
    const runtimes = { 'model-a': ['claude-code'], 'model-b': ['codex'] };
    const both = (default_model: string) =>
      config({
        runtimes: ['claude-code', 'codex'],
        model_connections: [
          { ...connection, model_runtimes: runtimes, model_efforts: undeclaredEfforts(runtimes) },
        ],
        default_model,
      });
    const shows = (...parts: string[]) => {
      for (const part of parts) {
        expect(settings()).toHaveAccessibleDescription(expect.stringContaining(part));
      }
      expect(settings()).not.toHaveAccessibleDescription(expect.stringContaining('unavailable'));
    };

    beforeEach(() => void vi.mocked(getAgentConfig).mockResolvedValue(both('model-a')));

    it('moves to an agent that runs the default model of now', async () => {
      const { answer } = await revisit();
      shows('Claude Code', 'model-a');
      await answer(both('model-b'));
      shows('Codex', 'model-b');
    });

    it('keeps an agent the owner picked, though it cannot run the default model of now', async () => {
      const { answer } = await revisit();
      chooseIn('Agent', 'Codex');
      chooseIn('Agent', 'Claude Code');
      await answer(both('model-b'));
      expect(settings()).toHaveAccessibleDescription(expect.stringContaining('Claude Code'));
      expect(settings()).toHaveAccessibleDescription(expect.stringContaining('unavailable'));
    });

    it('keeps the agent of a model picked before the answer', async () => {
      const { answer } = await revisit();
      chooseIn('Model', 'model-a');
      await answer(both('model-b'));
      shows('Claude Code', 'model-a');
    });
  });

  it('says so when the project it opened for is gone', async () => {
    const { answer } = await revisit({ initialRepo: 'owner/a' });
    expect(project()).toHaveAccessibleName(/a$/);
    await answer(config({ repos: ['owner/b'] }));
    expect(await screen.findByText(/owner\/a/)).toBeInTheDocument();
    expect(project()).not.toHaveAccessibleName(/a$/);
  });

  it('shows the failure of the read behind it', async () => {
    const { now } = await revisit();
    await act(async () => now.reject(new Error('down')));
    expect(await screen.findByText('down')).toBeInTheDocument();
  });

  it('waits for its own answers after the session changed', async () => {
    const first = render(<TaskComposer />);
    await screen.findByRole('textbox', { name: 'What shall we build?' });
    first.unmount();
    clearAccountResources();
    vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
    render(<TaskComposer />);
    expect(screen.queryByRole('button', { name: /^Project:/ })).toBeNull();
  });
});

describe('typing a task', () => {
  it('draws each keystroke once and saves it as it is typed', async () => {
    let commits = 0;
    render(
      <Profiler id="composer" onRender={() => (commits += 1)}>
        <TaskComposer />
      </Profiler>,
    );
    await waitFor(() => expect(project()).toBeInTheDocument());
    await act(async () => {});
    const draws: number[] = [];
    for (const text of ['F', 'Fi', 'Fix']) {
      const before = commits;
      fireEvent.change(box(), { target: { value: text } });
      draws.push(commits - before);
      const saved = localStorage.getItem(composerDraftStorageKey('alice', 'new-task'));
      expect(JSON.parse(JSON.parse(saved!).value)).toMatchObject({ task: text });
    }
    expect(draws).toEqual([1, 1, 1]);
  });
});

describe('a New task page opened after its task was run', () => {
  const run = () => screen.getByRole('button', { name: /^Run/ });

  /**
   * Runs a task whose create and branch list answer when the test says. `beforeRun` acts once the
   * task is typed.
   */
  async function runTask(beforeRun?: () => Promise<void>) {
    const branches = deferred<RepoBranchesApi>();
    const created = deferred<AgentJobApi>();
    vi.mocked(listRepoBranches).mockReturnValue(branches.promise);
    vi.mocked(createAgentJob).mockReturnValue(created.promise);
    const page = render(<TaskComposer initialRepo="owner/a" />);
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Running task' } });
    await beforeRun?.();
    await waitFor(() => expect(run()).toBeEnabled());
    fireEvent.click(run());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledOnce());
    return {
      page,
      branchesRead: () =>
        act(async () =>
          branches.resolve({ default: 'main', branches: ['main', 'dev'], truncated: false }),
        ),
      taskCreated: () => act(async () => created.resolve({ id: 'job' } as AgentJobApi)),
    };
  }

  async function expectNoDraft() {
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('');
  }

  it('is empty when the branch list arrived while the task was created', async () => {
    const { page, branchesRead, taskCreated } = await runTask();
    await branchesRead();
    // The default is the list's, not a choice to keep.
    expect(localStorage.getItem('agents.composer.draft.alice:new-task')).not.toContain('main');
    await taskCreated();
    page.unmount();
    await expectNoDraft();
  });

  it('is empty when the branch list arrived after the task was created', async () => {
    const { page, branchesRead, taskCreated } = await runTask();
    await taskCreated();
    await branchesRead();
    page.unmount();
    await expectNoDraft();
  });

  it.each([
    [
      'Back returned from GitHub',
      async () => {
        vi.mocked(githubAccessUrl).mockResolvedValue('https://github.test/login/oauth/authorize');
        await act(async () => void requestGitHubAccess('manage'));
        expect(leaveFor).toHaveBeenCalledOnce();
        await act(async () => void window.dispatchEvent(new Event('pageshow')));
      },
    ],
    [
      'a trip to GitHub failed',
      async () => {
        vi.mocked(githubAccessUrl).mockRejectedValue(new Error('down'));
        await act(async () => void requestGitHubAccess('manage'));
        expect(await screen.findByText('down')).toBeInTheDocument();
      },
    ],
  ])('is empty when %s before the task was run', async (_, trip) => {
    const { page, taskCreated } = await runTask(trip);
    await taskCreated();
    page.unmount();
    await expectNoDraft();
  });

  /** Opens New task again, which shows the running task's text, while its create is out. */
  async function reopen() {
    const { page, taskCreated } = await runTask();
    page.unmount();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Running task');
    await waitFor(() => expect(project()).toHaveAccessibleName(/a$/));
    return taskCreated;
  }

  async function pickOther() {
    fireEvent.click(project());
    const menu = await screen.findByRole('dialog', { name: 'Project' });
    fireEvent.click(within(menu).getByRole('button', { name: 'owner/b' }));
    await waitFor(() => expect(project()).toHaveAccessibleName(/b$/));
  }

  async function expectKept() {
    expect(box()).toHaveValue('Running task');
    cleanup();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Running task');
  }

  it('keeps the same text for another project when the first task is created', async () => {
    const taskCreated = await reopen();
    await pickOther();
    await taskCreated();
    await expectKept();
  });

  it('keeps the same text cleared and typed again', async () => {
    const taskCreated = await reopen();
    fireEvent.change(box(), { target: { value: '' } });
    fireEvent.change(box(), { target: { value: 'Running task' } });
    await taskCreated();
    await expectKept();
  });

  it('keeps the text of a second run for another project that fails', async () => {
    const taskCreated = await reopen();
    await pickOther();
    const second = deferred<AgentJobApi>();
    vi.mocked(createAgentJob).mockReturnValue(second.promise);
    await waitFor(() => expect(run()).toBeEnabled());
    fireEvent.click(run());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(2));
    await taskCreated();
    await act(async () => second.reject(new Error('refused')));
    expect(await screen.findByText('refused')).toBeInTheDocument();
    await expectKept();
  });

  it('runs on the branch saved with the draft before the list is read again', async () => {
    vi.mocked(listRepoBranches).mockResolvedValue({
      default: 'main',
      branches: ['main', 'dev'],
      truncated: false,
    });
    const page = render(<TaskComposer initialRepo="owner/a" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Branch' }));
    fireEvent.click(await screen.findByRole('option', { name: 'dev' }));
    page.unmount();

    await runTask();
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ base_ref: 'dev' });
  });

  it('names no branch for a temporary workspace, though the draft carried one', async () => {
    carryIntoNewTask('alice', {
      repo: TEMPORARY_WORKSPACE,
      runtime: 'claude-code',
      chosenModel: '',
      chosenModelConnectionId: '',
      effort: '',
      branch: 'main',
    });
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'job' } as AgentJobApi);
    render(<TaskComposer />);
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Try it' } });
    await waitFor(() => expect(run()).toBeEnabled());
    fireEvent.click(run());
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledOnce());
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ repo: null });
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('base_ref');
  });
});
