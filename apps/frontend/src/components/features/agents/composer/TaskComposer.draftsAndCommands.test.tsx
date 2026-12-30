// @vitest-environment jsdom
import { agentConfig, offering, repoBranches, TEST_CONNECTION } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import { getInsights } from '@/lib/api/insights';
vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));
import { getUserProfile } from '@/lib/api/userProfile';
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));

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
  vi.mocked(listEnvironments).mockReset().mockResolvedValue(environmentList());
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

import { chooseIn, chosen } from '@/test/runSettings';

import { environmentList, globalEnvironment } from '@/test/environments';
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

describe('durable new-task drafts', () => {
  beforeEach(() => {
    account.id = 'alice';
    sessionStorage.clear();
    navigation.push.mockReset();
    vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
    vi.mocked(listRepoBranches).mockReset().mockResolvedValue(repoBranches('dev', 'main'));
    vi.mocked(listSkills).mockResolvedValue([]);
    vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    vi.mocked(createAgentJob).mockReset();
  });
  afterEach(cleanup);

  it('restores exact unsent text and validated repository and branch choices after navigation', async () => {
    const first = render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: '  Review this change\ncarefully.  ' },
    });
    fireEvent.click(screen.getByLabelText('Branch'));
    fireEvent.click(screen.getByRole('option', { name: 'main' }));
    first.unmount();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('  Review this change\ncarefully.  ');
    await waitFor(() => expect(screen.getByLabelText('Branch')).toHaveValue('main'));
    expect(await repositoryButton()).toHaveAccessibleName('Project: owner/repository');
  });

  it('preserves an unsent branch while its validation read is still pending', async () => {
    const first = render(<TaskComposer />);
    await chooseRepository();
    fireEvent.click(screen.getByLabelText('Branch'));
    fireEvent.click(screen.getByRole('option', { name: 'main' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Original draft' } });
    first.unmount();
    vi.mocked(listRepoBranches).mockImplementationOnce(() => new Promise(() => undefined));
    const second = render(<TaskComposer />);
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Updated draft' } });
    await waitFor(() => expect(listRepoBranches).toHaveBeenCalledTimes(2));
    second.unmount();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Updated draft');
    await waitFor(() => expect(screen.getByLabelText('Branch')).toHaveValue('main'));
  });

  it('keeps a model the owner chose here across a visit', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...offering(['model-a', 'model-b']), default_model: 'model-a' }),
    );
    const first = render(<TaskComposer />);
    await chooseRepository();
    chooseIn('Model', 'model-b');
    first.unmount();
    render(<TaskComposer />);
    await waitFor(() => expect(getAgentConfig).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(chosen('Model')).toHaveAccessibleName('model-b'));
  });

  it('never saves the resolved model as a pick of its own', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...offering(['model-a', 'model-b', 'model-c']), default_model: 'model-a' }),
    );
    const first = render(<TaskComposer />);
    await chooseRepository();
    expect(chosen('Model')).toHaveAccessibleName('model-a');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep this text' } });
    first.unmount();
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...offering(['model-a', 'model-c']), default_model: 'model-c' }),
    );
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Keep this text');
    await waitFor(() => expect(chosen('Model')).toHaveAccessibleName('model-c'));
  });

  it('does not navigate another account after an earlier account submission resolves', async () => {
    let finish!: (job: AgentJobApi) => void;
    vi.mocked(createAgentJob).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const view = render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Alice task' } });
    await runWhenReady();
    await waitFor(() => expect(finish).toBeDefined());
    account.id = 'bob';
    view.rerender(<TaskComposer />);
    fireEvent.change(await screen.findByRole('textbox'), { target: { value: 'Bob draft' } });
    await act(async () => finish({ id: 'alice-task' } as AgentJobApi));
    expect(navigation.push).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox')).toHaveValue('Bob draft');
    account.id = 'alice';
    view.rerender(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('');
  });

  it('clears an accepted draft while retaining a draft edited during an in-flight request', async () => {
    let finish!: (job: AgentJobApi) => void;
    vi.mocked(createAgentJob).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const first = render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'First task' } });
    await runWhenReady();
    await waitFor(() => expect(finish).toBeDefined());
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Next task' } });
    await act(async () => finish({ id: 'accepted-task' } as AgentJobApi));
    first.unmount();
    const second = render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('Next task');
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'next-task' } as AgentJobApi);
    await waitFor(() => expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /Run/ }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/next-task'));
    second.unmount();
    render(<TaskComposer />);
    expect(await screen.findByRole('textbox')).toHaveValue('');
  });

  it('retries a failed initial configuration read without losing the draft', async () => {
    vi.mocked(getAgentConfig).mockRejectedValueOnce(new Error('Unavailable'));
    render(<TaskComposer />);
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    await screen.findByRole('textbox');
    await waitFor(() => expect(screen.queryByText('Unavailable')).not.toBeInTheDocument());
    expect(getAgentConfig).toHaveBeenCalledWith({ fresh: true });
  });
});

describe('TaskComposer plugins', () => {
  const plugin = {
    plugin: 'code-review@claude-plugins-official',
    marketplace: 'anthropics/claude-plugins-official',
  };
  beforeEach(() => {
    account.id = 'alice';
    sessionStorage.clear();
    navigation.push.mockReset();
    vi.mocked(getAgentConfig)
      .mockReset()
      .mockResolvedValue(
        config({ runtimes: ['claude-code', 'pi'], plugin_runtimes: ['claude-code'] }),
      );
    vi.mocked(listRepoBranches).mockReset().mockResolvedValue(repoBranches('dev'));
    vi.mocked(listSkills).mockResolvedValue([]);
    vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    vi.mocked(createAgentJob)
      .mockReset()
      .mockResolvedValue({ id: 'plugin-task' } as AgentJobApi);
  });
  afterEach(cleanup);

  async function openPlugins() {
    // `initialRepo` is applied a render after the textbox appears, and the
    // composer is busy again while that repository's environments load.
    await screen.findByLabelText('Branch');
    const menu = await openAttachMenu();
    fireEvent.click(within(menu).getByRole('menuitem', { name: /Plugins/ }));
    await screen.findByRole('button', { name: 'Done' });
    return screen.getByRole('dialog', { name: 'Plugins' });
  }

  async function selectPlugin() {
    const dialog = within(await openPlugins());
    fireEvent.change(dialog.getByLabelText('Plugin'), { target: { value: plugin.plugin } });
    fireEvent.change(dialog.getByLabelText(/Marketplace source/), {
      target: { value: plugin.marketplace },
    });
    fireEvent.click(dialog.getByRole('button', { name: 'Add plugin' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Done' }));
  }

  it.each(['Review the change', '/goal Review the change'])(
    'sends selected plugins with %s',
    async (prompt) => {
      render(<TaskComposer initialRepo="owner/repository" />);
      const box = await screen.findByRole('textbox', { name: 'What shall we build?' });
      await selectPlugin();
      fireEvent.change(box, { target: { value: prompt } });
      await runWhenReady();
      await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
      expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ plugins: [plugin] });
      expect(vi.mocked(createAgentJob).mock.calls[0][0].goal).toEqual(
        prompt.startsWith('/goal') ? { objective: 'Review the change' } : undefined,
      );
    },
  );

  it.each(['pi'])('submits npm packages for %s without a marketplace', async (runtime) => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ runtimes: [runtime], plugin_runtimes: [runtime] }),
    );
    render(<TaskComposer initialRepo="owner/repository" />);
    const box = await screen.findByRole('textbox');
    const dialog = within(await openPlugins());
    fireEvent.change(dialog.getByLabelText(/^npm package/), {
      target: { value: 'npm:@scope/plugin@1.2.3' },
    });
    fireEvent.click(dialog.getByRole('button', { name: 'Add plugin' }));
    fireEvent.click(dialog.getByRole('button', { name: 'Done' }));
    fireEvent.change(box, { target: { value: 'Review' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      runtime,
      plugins: [{ plugin: '@scope/plugin@1.2.3' }],
    });
  });

  it('blocks incompatible plugin formats when switching between supported agents', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ runtimes: ['claude-code', 'pi'], plugin_runtimes: ['claude-code', 'pi'] }),
    );
    render(<TaskComposer initialRepo="owner/repository" />);
    const box = await screen.findByRole('textbox');
    await selectPlugin();
    fireEvent.change(box, { target: { value: 'Review' } });
    chooseIn('Agent', 'pi');
    expect(screen.getByRole('alert')).toHaveTextContent('Selected plugins do not match pi');
    expect(screen.getByRole('button', { name: /Run/ })).toBeDisabled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(createAgentJob).not.toHaveBeenCalled();
    chooseIn('Agent', 'Claude Code');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({ plugins: [plugin] });
  });

  it('restores selections after navigation and isolates accounts', async () => {
    const first = render(<TaskComposer initialRepo="owner/repository" />);
    await screen.findByRole('textbox');
    await selectPlugin();
    first.unmount();
    const second = render(<TaskComposer initialRepo="owner/repository" />);
    expect(within(await openPlugins()).getByText(plugin.plugin)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    account.id = 'bob';
    second.rerender(<TaskComposer initialRepo="owner/repository" />);
    expect(within(await openPlugins()).getByText('No plugins selected.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    account.id = 'alice';
    second.rerender(<TaskComposer initialRepo="owner/repository" />);
    expect(within(await openPlugins()).getByText(plugin.plugin)).toBeInTheDocument();
  });

  it('retains incompatible selections and blocks submission until they are removed', async () => {
    render(<TaskComposer initialRepo="owner/repository" />);
    const box = await screen.findByRole('textbox');
    await selectPlugin();
    fireEvent.change(box, { target: { value: '/goal Review the change' } });
    chooseIn('Agent', 'pi');
    expect(screen.getByRole('alert')).toHaveTextContent('pi does not support plugins');
    expect(screen.getByRole('button', { name: /Run/ })).toBeDisabled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(createAgentJob).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Manage plugins' }));
    await screen.findByRole('button', { name: 'Done' });
    const dialog = within(screen.getByRole('dialog', { name: 'Plugins' }));
    expect(dialog.getByText(plugin.plugin)).toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: `Remove ${plugin.plugin}` }));
    fireEvent.click(dialog.getByRole('button', { name: 'Done' }));
    expect(screen.getByRole('button', { name: /Run/ })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: /Run/ }));
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('plugins');
  });

  it('hides plugin setup when the control plane advertises no support', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    render(<TaskComposer />);
    expect(
      within(await openAttachMenu()).queryByRole('menuitem', { name: /Plugins/ }),
    ).not.toBeInTheDocument();
  });
});

// `/goal` is the one thing this composer can be told that is not a message. The
// rule that separates the two is the feature; the request it produces is the
// contract with the control plane.
describe('TaskComposer goal command', () => {
  beforeEach(() => {
    vi.mocked(listSkills).mockResolvedValue([]);
    vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
    vi.mocked(getMcpConnectionCapabilities).mockResolvedValue([]);
    vi.mocked(uploadAttachment).mockReset();
    vi.mocked(deleteAttachment).mockReset();
    navigation.push.mockReset();
    vi.mocked(createAgentJob).mockReset();
    vi.mocked(getAgentConfig).mockReset();
    vi.mocked(listRepoBranches).mockReset();
    vi.mocked(listRepoBranches).mockResolvedValue(repoBranches('dev', 'main'));
    vi.mocked(getAgentConfig).mockResolvedValue(config());
  });

  afterEach(() => cleanup());

  async function composer() {
    render(<TaskComposer />);
    const box = await screen.findByRole('textbox');
    await chooseRepository();
    box.focus();
    return box;
  }

  function menu() {
    return screen.queryByRole('listbox', { name: 'Commands' });
  }

  it('offers the goal command from the first slash', async () => {
    const box = await composer();
    fireEvent.change(box, { target: { value: '/' } });
    expect(menu()).toBeInTheDocument();
    expect(within(menu()!).getByRole('option', { name: /Goal/ })).toBeInTheDocument();
    expect(
      within(menu()!).getByText('Set or view the goal for a long-running task'),
    ).toBeInTheDocument();
    expect(box).toHaveFocus();

    fireEvent.change(box, { target: { value: '/go' } });
    expect(menu()).toBeInTheDocument();
  });

  it('offers no goal to an agent that cannot report on one, and says so of a typed one', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ goal_runtimes: ['codex'] }));
    const box = await composer();
    fireEvent.change(box, { target: { value: 'Look around' } });
    await untilRunnable();
    fireEvent.change(box, { target: { value: '/go' } });
    expect(menu()).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    expect(await screen.findByRole('menuitem', { name: 'Upload files' })).toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Goal/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));

    fireEvent.change(box, { target: { value: '/goal make the suite pass' } });
    await untilRunnable();
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByRole('status')).toHaveTextContent(
      'This agent cannot report progress on a goal',
    );
    expect(createAgentJob).not.toHaveBeenCalled();
    expect(box).toHaveValue('/goal make the suite pass');
  });

  it('opens Add without leaving slash suggestions behind it', async () => {
    const box = await composer();
    fireEvent.change(box, { target: { value: '/go' } });
    expect(menu()).toBeInTheDocument();
    await untilIdle();
    fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
    expect(menu()).not.toBeInTheDocument();
    expect(screen.getByRole('menu')).toBeInTheDocument();
    expect(box).toHaveValue('/go');
    fireEvent.click(screen.getByRole('menuitem', { name: /Goal/ }));
    expect(box).toHaveValue('/goal ');
    expect(box).toHaveFocus();
    expect(createAgentJob).not.toHaveBeenCalled();
  });

  it('choosing the command writes it into the box and keeps the caret there', async () => {
    const box = await composer();
    fireEvent.change(box, { target: { value: '/go' } });
    fireEvent.keyDown(box, { key: 'ArrowDown' });
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(createAgentJob).not.toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(box).toHaveValue('/goal ');
    expect(box).toHaveFocus();

    fireEvent.change(box, { target: { value: '/go' } });
    fireEvent.keyDown(box, { key: 'Escape' });
    expect(menu()).not.toBeInTheDocument();
    expect(box).toHaveValue('/go');
  });

  it('asks for the rest of the sentence when /goal carries no objective', async () => {
    const box = await composer();
    fireEvent.change(box, { target: { value: '/goal ' } });
    await untilRunnable();
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByRole('status')).toHaveTextContent('Add what “done” means');
    expect(createAgentJob).not.toHaveBeenCalled();
    expect(navigation.push).not.toHaveBeenCalled();
    expect(box).toHaveValue('/goal ');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    fireEvent.change(box, { target: { value: '/goal make the suite pass' } });
    expect(screen.queryByText(/Add what “done” means/)).not.toBeInTheDocument();
  });

  it('creates exactly one task for /goal <objective>, with the objective as its first turn', async () => {
    vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
    const box = await composer();
    fireEvent.change(box, { target: { value: '/goal make the suite pass' } });
    await untilRunnable();
    fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      repo: 'owner/repository',
      task_prompt: 'make the suite pass',
      goal: { objective: 'make the suite pass' },
      runtime: 'claude-code',
      model: 'model-a',
      model_connection_id: TEST_CONNECTION,
      base_ref: 'dev',
    });
    expect(vi.mocked(createAgentJob).mock.calls[0][0].goal).not.toHaveProperty('max_rounds');
    expect(navigation.push).toHaveBeenCalledWith('/ajob_1');
  });

  it('keeps the command in the box when the task could not be created', async () => {
    vi.mocked(createAgentJob).mockRejectedValue(new Error('repository is not accessible'));
    const box = await composer();
    fireEvent.change(box, { target: { value: '/goal make the suite pass' } });
    await untilRunnable();
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByRole('alert')).toHaveTextContent('repository is not accessible');
    expect(box).toHaveValue('/goal make the suite pass');
    expect(navigation.push).not.toHaveBeenCalled();
  });
});
