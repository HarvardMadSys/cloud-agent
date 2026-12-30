// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentConfigApi } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';

import { TaskComposer } from './TaskComposer';
import { announceModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { composerDraftStorageKey } from './useComposerDraft';
import { agentConfig, undeclaredEfforts } from '@/test/connectionConfig';
import { chooseIn, chosen, composerControl } from '@/test/runSettings';
import { environmentList } from '@/test/environments';
import '@/test/composerParts';
import { loadPopupParts } from '@/test/popupParts';

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => navigation, usePathname: () => '/' }));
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

const CONNECTION = 'mconn_0123456789abcdef0123456789abcdef';
const OTHER = 'mconn_fedcba9876543210fedcba9876543210';

/** Two connections both list `shared`; only the first speaks to Codex. */
function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/repository'],
    runtimes: ['claude-code', 'codex'],
    default_model: 'shared',
    default_model_connection_id: OTHER,
    model_connections_enabled: true,
    model_connections: [
      {
        id: CONNECTION,
        name: 'My provider',
        models: ['shared', 'mine'],
        model_runtimes: { shared: ['codex'], mine: ['codex'] },
        model_efforts: undeclaredEfforts({ shared: ['codex'], mine: ['codex'] }),
      },
      {
        id: OTHER,
        name: 'Other provider',
        models: ['shared', 'other-only'],
        model_runtimes: { shared: ['claude-code'], 'other-only': ['claude-code'] },
        model_efforts: undeclaredEfforts({
          shared: ['claude-code'],
          'other-only': ['claude-code'],
        }),
      },
    ],
    github_connected: true,
    github_install_url: null,
    ...overrides,
  });
}

const choose = chooseIn;

async function chooseRepository() {
  fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
  const dialog = await screen.findByRole('dialog', { name: 'Project' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
  await screen.findByLabelText('Branch');
}

async function runWhenReady() {
  await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
}

function savedDraft(): Record<string, unknown> {
  const stored = JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'new-task'))!);
  return JSON.parse(stored.value);
}

function storeDraft(fields: Record<string, unknown>) {
  localStorage.setItem(
    composerDraftStorageKey('alice', 'new-task'),
    JSON.stringify({
      version: 1,
      revision: 1,
      value: JSON.stringify({
        task: 'Kept',
        repo: '',
        runtime: '',
        chosenModel: '',
        chosenModelConnectionId: '',
        effort: '',
        branch: '',
        plugins: [],
        ...fields,
      }),
    }),
  );
}

beforeAll(loadPopupParts);

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  navigation.push.mockReset();
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
  vi.mocked(listEnvironments).mockResolvedValue(environmentList());
  vi.mocked(listRepoBranches)
    .mockReset()
    .mockResolvedValue({ default: 'dev', branches: ['dev'], truncated: false });
  vi.mocked(createAgentJob)
    .mockReset()
    .mockResolvedValue({ id: 'ajob_1' } as never);
  vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
});
afterEach(cleanup);

describe('TaskComposer model sources', () => {
  it('offers a connection only to the agents that speak its protocol', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run on my key' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    fireEvent.click(composerControl('Model'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'shared · Other provider',
      'other-only',
    ]);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    choose('Agent', 'Codex');
    expect(chosen('Model')).toHaveAccessibleName('shared · Other provider (unavailable)');
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
    fireEvent.click(composerControl('Model'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'shared · Other provider (unavailable)',
      'shared · My provider',
      'mine',
    ]);
  });

  it('sends a personal model with its connection and no effort', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    choose('Model', 'shared · My provider');
    expect(chosen('Model')).toHaveAccessibleName('shared · My provider');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run on my key' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    const body = vi.mocked(createAgentJob).mock.calls[0][0];
    expect(body).toMatchObject({
      runtime: 'codex',
      model: 'shared',
      model_connection_id: CONNECTION,
    });
    expect(body).not.toHaveProperty('reasoning_effort');
  });

  it('says that no model is chosen yet, and leads to the list', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ default_model: null, default_model_connection_id: null }),
    );
    render(<TaskComposer />);
    const line = await screen.findByText('No model is chosen yet.');
    expect(line.closest('[role="status"]')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Choose model' }));
    const models = within(await screen.findByRole('dialog')).getByRole('listbox', {
      name: 'Model',
    });
    fireEvent.click(within(models).getByRole('option', { name: 'shared · Other provider' }));
    expect(screen.queryByText('No model is chosen yet.')).not.toBeInTheDocument();
    expect(chosen('Model')).toHaveAccessibleName('shared · Other provider');
  });

  it.each([
    ['a model is chosen', {}],
    ['the chosen one is unavailable', { default_model: 'retired' }],
    [
      'the service cannot start a task',
      {
        default_model: null,
        default_model_connection_id: null,
        github_load_status: 'unavailable' as const,
      },
    ],
    [
      'a connection has to be set up first',
      { default_model: null, model_connections: [], model_connection_required: true },
    ],
    [
      'only a plan offers models, and a connection has to be set up first',
      {
        default_model: null,
        default_model_connection_id: null,
        model_connections: [],
        model_connection_required: true,
        subscription_sources: [
          {
            id: 'sub_claude-code',
            name: 'Claude',
            agent: 'Claude Code',
            models: ['opus'],
            model_runtimes: { opus: ['claude-code'] },
            model_efforts: {},
          },
        ],
      },
    ],
  ])('says nothing of choosing a model while %s', async (_, overrides) => {
    vi.mocked(getAgentConfig).mockResolvedValue(config(overrides));
    render(<TaskComposer />);
    await screen.findByRole('button', { name: 'Agent, model and reasoning' });
    expect(screen.queryByText('No model is chosen yet.')).not.toBeInTheDocument();
  });

  it('keeps a personal pick and its source in the draft across a visit', async () => {
    const first = render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    choose('Model', 'shared · My provider');
    await waitFor(() =>
      expect(savedDraft()).toMatchObject({
        chosenModel: 'shared',
        chosenModelConnectionId: CONNECTION,
      }),
    );
    first.unmount();
    render(<TaskComposer />);
    await waitFor(() => expect(chosen('Model')).toHaveAccessibleName('shared · My provider'));
  });

  it('holds Run on a pick whose connection is gone, instead of a namesake', async () => {
    storeDraft({
      repo: 'owner/repository',
      runtime: 'codex',
      chosenModel: 'shared',
      chosenModelConnectionId: 'mconn_ffffffffffffffffffffffffffffffff',
    });
    render(<TaskComposer />);
    expect(
      await screen.findByText(/shared · personal connection \(unavailable\) cannot run with codex/),
    ).toBeVisible();
    expect(chosen('Model')).toHaveAccessibleName('shared · personal connection (unavailable)');
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
    choose('Model', 'shared · My provider');
    expect(screen.queryByText(/cannot run with/)).toBeNull();
    expect(chosen('Model')).toHaveAccessibleName('shared · My provider');
  });

  it('starts on a remembered connection and an agent it serves, and asks again for one it does not', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ default_model: 'mine', default_model_connection_id: CONNECTION }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run on my key' } });
    // Claude Code is the first agent, and the connection does not serve it.
    expect(chosen('Agent')).toHaveAccessibleName('Codex');
    expect(chosen('Model')).toHaveAccessibleName('mine');
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    choose('Agent', 'Claude Code');
    expect(chosen('Model')).toHaveAccessibleName('mine (unavailable)');
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
  });

  it('starts on the first agent, and asks, where none runs the remembered model', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ default_model: 'gone', default_model_connection_id: CONNECTION }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run on my key' } });
    expect(chosen('Agent')).toHaveAccessibleName('Claude Code');
    expect(chosen('Model')).toHaveAccessibleName('gone (unavailable)');
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
  });

  it('keeps the agent and model it opened on when a re-read resolves another default', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ default_model: 'mine', default_model_connection_id: CONNECTION }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    expect(chosen('Agent')).toHaveAccessibleName('Codex');
    vi.mocked(getAgentConfig).mockResolvedValue(config());
    const reads = vi.mocked(getAgentConfig).mock.calls.length;
    act(() => announceModelConnectionsChanged());
    await waitFor(() => expect(vi.mocked(getAgentConfig).mock.calls.length).toBeGreaterThan(reads));
    await waitFor(() => expect(chosen('Model')).toHaveAccessibleName('mine'));
    expect(chosen('Agent')).toHaveAccessibleName('Codex');
  });

  it('restores a personal pick from the GitHub return receipt', async () => {
    sessionStorage.setItem(
      'agents.composer.draft:alice',
      JSON.stringify({
        value: {
          task: 'Back from GitHub',
          repo: 'owner/repository',
          runtime: 'codex',
          chosenModel: 'mine',
          chosenModelConnectionId: CONNECTION,
        },
        savedAt: Date.now(),
      }),
    );
    render(<TaskComposer />);
    await waitFor(() => expect(chosen('Model')).toHaveAccessibleName('mine'));
  });

  it('offers a Messages connection to Claude Code only, and runs Claude Code on it', async () => {
    const messages = 'mconn_fedcba9876543210fedcba9876543210';
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connections: [
          {
            id: CONNECTION,
            name: 'My provider',
            models: ['shared', 'mine'],
            model_runtimes: { shared: ['codex'], mine: ['codex'] },
            model_efforts: undeclaredEfforts({ shared: ['codex'], mine: ['codex'] }),
          },
          {
            id: messages,
            name: 'Claude gateway',
            models: ['shared'],
            model_runtimes: { shared: ['claude-code'] },
            model_efforts: undeclaredEfforts({ shared: ['claude-code'] }),
          },
        ],
      }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    expect(chosen('Agent')).toHaveAccessibleName('Claude Code');
    fireEvent.click(composerControl('Model'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'shared · Claude gateway',
    ]);
    fireEvent.click(screen.getByRole('option', { name: 'shared · Claude gateway' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run Claude on my key' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    const body = vi.mocked(createAgentJob).mock.calls[0][0];
    expect(body).toMatchObject({
      runtime: 'claude-code',
      model: 'shared',
      model_connection_id: messages,
    });
    expect(body).not.toHaveProperty('reasoning_effort');
  });

  it('runs Codex on a model verified only for Chat, without saying how it is reached', async () => {
    const chat = 'mconn_0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f';
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connections: [
          {
            id: chat,
            name: 'Chat provider',
            models: ['chat-model', 'new-model'],
            model_runtimes: { 'chat-model': ['claude-code', 'codex', 'kilo', 'opencode', 'pi'] },
            model_efforts: undeclaredEfforts({
              'chat-model': ['claude-code', 'codex', 'kilo', 'opencode', 'pi'],
            }),
          },
        ],
      }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    fireEvent.click(composerControl('Model'));
    const options = screen.getAllByRole('option').map((option) => option.textContent);
    expect(options).toContain('chat-model');
    expect(options.some((option) => option?.includes('new-model'))).toBe(false);
    expect(options.some((option) => option?.includes('Chat Completions'))).toBe(false);
    fireEvent.click(screen.getByRole('option', { name: 'chat-model' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run Codex on Chat' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      runtime: 'codex',
      model: 'chat-model',
      model_connection_id: chat,
    });
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('reasoning_effort');
  });
});

describe('local account model onboarding', () => {
  it('offers an actionable setup link and nothing to run', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connection_required: true,
        default_model: null,
        model_connections: [],
      }),
    );
    render(<TaskComposer />);
    expect(await screen.findByRole('link', { name: 'Set up a model connection' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );
    expect(screen.getByText(/^Add the Base URL, API key and model ID/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
  });

  it('honors an explicit disabled gate even if a stale response still contains personal models', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connection_required: true,
        model_connections_enabled: false,
        default_model: 'shared',
        default_model_connection_id: CONNECTION,
      }),
    );
    render(<TaskComposer />);
    await screen.findByText('Model connections are unavailable');
    expect(
      screen.queryByRole('link', { name: 'Set up a model connection' }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
  });

  it('refreshes setup after a verified save, then holds a disabled same-name source without fallback', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connection_required: true,
        default_model: null,
        model_connections: [],
      }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep my unsent task' } });
    choose('Agent', 'Codex');
    vi.mocked(getAgentConfig).mockResolvedValue(config({ default_model: null }));
    act(() => announceModelConnectionsChanged());
    await waitFor(() =>
      expect(
        screen.queryByRole('link', { name: 'Set up a model connection' }),
      ).not.toBeInTheDocument(),
    );
    choose('Model', 'shared · My provider');
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    vi.mocked(getAgentConfig).mockResolvedValue(config({ model_connections: [] }));
    act(() => announceModelConnectionsChanged());
    await waitFor(() =>
      expect(chosen('Model')).toHaveAccessibleName('shared · personal connection (unavailable)'),
    );
    expect(screen.getByRole('textbox')).toHaveValue('Keep my unsent task');
    expect(screen.getByRole('button', { name: /^Run/ })).toBeDisabled();
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    expect(createAgentJob).not.toHaveBeenCalled();
  });
});

describe('models the deployment provides', () => {
  const PROVIDED = 'oconn_0123456789abcdef0123456789abcdef';
  const SPENT = 'oconn_fedcba9876543210fedcba9876543210';

  function provided(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
    return config({
      default_model: 'house-fast',
      default_model_connection_id: PROVIDED,
      provided_sources: [
        {
          id: PROVIDED,
          name: 'House models',
          models: ['house-fast', 'shared'],
          model_runtimes: { 'house-fast': ['codex'], shared: ['codex'] },
          model_efforts: {
            'house-fast': { codex: { status: 'supported', levels: ['low', 'high'], reason: '' } },
          },
          model_prices: {},
          model_context_lengths: {},
          model_notes: {},
        },
        {
          id: SPENT,
          name: 'Spent house',
          models: ['house-spent', 'house-idle'],
          model_runtimes: { 'house-spent': ['codex'], 'house-idle': ['codex'] },
          model_efforts: undeclaredEfforts({ 'house-spent': ['codex'], 'house-idle': ['codex'] }),
          model_prices: {},
          model_context_lengths: {},
          model_notes: {},
        },
      ],
      ...overrides,
    });
  }

  it('heads them by where they come from, with the administrator’s note on a model and nothing counted beside them', async () => {
    const [house, spent] = provided().provided_sources!;
    vi.mocked(getAgentConfig).mockResolvedValue(
      provided({
        provided_sources: [
          {
            ...house,
            model_notes: {
              'house-fast': { description: 'Fast, for small edits', recommended: true },
            },
          },
          spent,
        ],
      }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    fireEvent.click(composerControl('Model'));
    const listbox = screen.getByRole('listbox', { name: 'Model' });
    const groups = within(listbox)
      .getAllByRole('group')
      .map((group) => [
        document.getElementById(group.getAttribute('aria-labelledby')!)!.textContent,
        within(group)
          .getAllByRole('option')
          .map((option) => option.textContent),
      ]);
    expect(groups).toEqual([
      [
        'Included · House models',
        ['house-fast Fast, for small edits Recommended', 'shared · House models'],
      ],
      ['Included · Spent house', ['house-spent', 'house-idle']],
      ['Your connection · My provider', ['shared · My provider', 'mine']],
    ]);
    const fast = within(listbox).getByRole('option', { name: 'house-fast' });
    expect(fast).toHaveAccessibleDescription('Recommended Fast, for small edits');
    expect(screen.queryByText('Provided by this deployment')).toBeNull();
    expect(within(listbox).getByRole('option', { name: /house-spent/ })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    );
  });

  it('runs an owner with no connection of their own on a provided model, with no setup', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      provided({ model_connections: [], model_connection_required: false }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    expect(screen.queryByRole('link', { name: 'Set up a model connection' })).toBeNull();
    await waitFor(() => expect(chosen('Model')).toHaveAccessibleName('house-fast'));
    choose('Reasoning', 'High');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Run on the house' } });
    await runWhenReady();
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      runtime: 'codex',
      model: 'house-fast',
      model_connection_id: PROVIDED,
      reasoning_effort: 'high',
    });
  });
});
