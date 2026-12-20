// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentConfigApi } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { listKeptSignIns } from '@/lib/api/subscriptionLogins';
import { getUserProfile } from '@/lib/api/userProfile';

import { TaskComposer } from './TaskComposer';
import { composerDraftStorageKey } from './useComposerDraft';
import { agentConfig, undeclaredEfforts } from '@/test/connectionConfig';

// Few owners run an agent on their own plan with its vendor, so the new-task
// composer keeps that apart: its own mode, reached from one quiet line, and a
// box saying where the agent signs in. The default mode lists none of it.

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
vi.mock('@/lib/api/subscriptionLogins', () => ({ listKeptSignIns: vi.fn() }));
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

const CONNECTION = 'mconn_0123456789abcdef0123456789abcdef';
const USE = 'Run on your own subscription';
/** The way back names the owner's one connection. */
const LEAVE = 'Use My provider instead';

/** A connection that runs Claude Code and Codex; Claude Code and Grok Build on their plans. */
function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/repository'],
    runtimes: ['claude-code', 'codex', 'grok'],
    sign_in_only_runtimes: ['grok'],
    default_model: 'sonnet-5',
    default_model_connection_id: CONNECTION,
    model_connections_enabled: true,
    model_connections: [
      {
        id: CONNECTION,
        name: 'My provider',
        models: ['sonnet-5', 'gpt-6'],
        model_runtimes: { 'sonnet-5': ['claude-code'], 'gpt-6': ['codex'] },
        model_efforts: undeclaredEfforts({ 'sonnet-5': ['claude-code'], 'gpt-6': ['codex'] }),
      },
    ],
    subscription_sources: [
      {
        id: 'sub_claude-code',
        name: 'Claude',
        agent: 'Claude Code',
        models: ['opus'],
        model_runtimes: { opus: ['claude-code'] },
        model_efforts: {},
      },
      {
        id: 'sub_grok',
        name: 'Grok',
        agent: 'Grok Build',
        models: ['grok-4.7'],
        model_runtimes: { 'grok-4.7': ['grok'] },
        model_efforts: {},
      },
    ],
    github_connected: true,
    github_install_url: null,
    ...overrides,
  });
}

function options(label: string): string[] {
  fireEvent.click(screen.getByLabelText(label));
  const listed = screen.getAllByRole('option').map((option) => option.textContent ?? '');
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  return listed;
}

function choose(label: string, option: string) {
  fireEvent.click(screen.getByLabelText(label));
  fireEvent.click(screen.getByRole('option', { name: option }));
}

async function chooseRepository() {
  fireEvent.click(await screen.findByRole('button', { name: /^Repository:/ }));
  const dialog = await screen.findByRole('dialog', { name: 'Repository' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
  await screen.findByLabelText('Branch');
}

function savedDraft(): Record<string, unknown> {
  const stored = JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'new-task'))!);
  return JSON.parse(stored.value);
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
  vi.mocked(listKeptSignIns).mockReset().mockResolvedValue([]);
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
  vi.mocked(listRepoBranches)
    .mockReset()
    .mockResolvedValue({ default: 'dev', branches: ['dev'] });
  vi.mocked(createAgentJob)
    .mockReset()
    .mockResolvedValue({ id: 'ajob_1' } as never);
  vi.mocked(getAgentConfig).mockReset().mockResolvedValue(config());
});
afterEach(cleanup);

describe('TaskComposer own-subscription mode', () => {
  it('keeps an owner’s own plan out of the default mode, runs an agent on it from its own mode, and keeps the mode in the draft', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    expect(options('Agent')).toEqual(['Claude Code', 'Codex']);
    expect(options('Model')).toEqual(['sonnet-5']);
    expect(screen.queryByRole('region', { name: 'Your own subscription' })).toBeNull();
    expect(screen.getByRole('button', { name: USE })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: USE }));
    const box = screen.getByRole('region', { name: 'Your own subscription' });
    expect(box).toHaveTextContent('You sign in before the agent starts');
    expect(screen.getByRole('textbox')).toHaveFocus();
    expect(screen.queryByRole('button', { name: USE })).toBeNull();
    expect(options('Agent')).toEqual(['Claude Code', 'Grok Build']);
    // Nothing is picked for the owner: their default runs on a connection.
    expect(options('Model')).toEqual(['opus · your Claude plan']);
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7 · your Grok plan');
    expect(box).toHaveTextContent('You sign in to Grok before Grok Build starts');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'On my own plan' } });
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'subscription' }));
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      runtime: 'grok',
      model: 'grok-4.7',
      model_connection_id: 'sub_grok',
    });
  });

  it('says a chat on a kept sign-in starts signed in, and that sign-in comes first otherwise', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ kept_sign_in_runtimes: ['grok'] }));
    vi.mocked(listKeptSignIns).mockResolvedValue([
      { runtime: 'grok', agent: 'Grok Build', account: 'Grok', kept_at: '2026-12-20T00:00:00Z' },
    ]);
    render(<TaskComposer />);
    await chooseRepository();
    fireEvent.click(screen.getByRole('button', { name: USE }));
    const box = screen.getByRole('region', { name: 'Your own subscription' });
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7 · your Grok plan');
    await waitFor(() =>
      expect(box).toHaveTextContent('Your Grok sign-in for Grok Build is kept for your chats'),
    );
    // Claude Code's sign-in is never kept: nothing is asked of the list for it.
    choose('Agent', 'Claude Code');
    choose('Model', 'opus · your Claude plan');
    expect(box).toHaveTextContent('You sign in to Claude before Claude Code starts');
    expect(listKeptSignIns).toHaveBeenCalledOnce();
  });

  it('gives each mode back the agent and model it showed', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    choose('Model', 'gpt-6');
    fireEvent.click(screen.getByRole('button', { name: USE }));
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7 · your Grok plan');
    fireEvent.click(screen.getByRole('button', { name: LEAVE }));
    expect(screen.queryByRole('region', { name: 'Your own subscription' })).toBeNull();
    expect(screen.getByLabelText('Agent')).toHaveAccessibleDescription('Codex');
    expect(screen.getByLabelText('Model')).toHaveAccessibleDescription('gpt-6');
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'models', runtime: 'codex' }));
    fireEvent.click(screen.getByRole('button', { name: USE }));
    expect(screen.getByLabelText('Agent')).toHaveAccessibleDescription('Grok Build');
    expect(screen.getByLabelText('Model')).toHaveAccessibleDescription('grok-4.7 · your Grok plan');
  });

  it('comes back in the mode a draft was in', async () => {
    localStorage.setItem(
      composerDraftStorageKey('alice', 'new-task'),
      JSON.stringify({
        version: 1,
        revision: 1,
        value: JSON.stringify({
          task: 'Kept',
          repo: 'owner/repository',
          mode: 'subscription',
          runtime: 'grok',
          chosenModel: 'grok-4.7',
          chosenModelConnectionId: 'sub_grok',
          effort: '',
          branch: '',
          plugins: [],
        }),
      }),
    );
    render(<TaskComposer />);
    expect(await screen.findByRole('region', { name: 'Your own subscription' })).toBeVisible();
    await waitFor(() =>
      expect(screen.getByLabelText('Agent')).toHaveAccessibleDescription('Grok Build'),
    );
    expect(screen.getByLabelText('Model')).toHaveAccessibleDescription('grok-4.7 · your Grok plan');
  });

  it('asks for a connection in the default mode while only a plan could run', async () => {
    // `/config` counts no plan toward a connection: the default mode needs one.
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connections: [],
        default_model: null,
        default_model_connection_id: null,
        model_connection_required: true,
      }),
    );
    render(<TaskComposer />);
    expect(await screen.findByText('Connect your model to start a task')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: USE }));
    expect(screen.queryByText('Connect your model to start a task')).toBeNull();
    expect(screen.getByRole('region', { name: 'Your own subscription' })).toBeVisible();
  });

  it('opens in the mode an owner’s default model runs in, names what the default mode runs on, and says a model connection where no one name does', async () => {
    const onPlan = { default_model: 'opus', default_model_connection_id: 'sub_claude-code' };
    vi.mocked(getAgentConfig).mockResolvedValue(config(onPlan));
    const { unmount } = render(<TaskComposer />);
    const named = await screen.findByRole('region', { name: 'Your own subscription' });
    expect(named).toBeVisible();
    expect(named).toHaveTextContent('not on My provider.');
    expect(within(named).getByRole('button', { name: LEAVE })).toBeVisible();
    await chooseRepository();
    expect(screen.getByLabelText('Model')).toHaveAccessibleDescription('opus · your Claude plan');
    unmount();

    const [mine] = config().model_connections;
    const other = { ...mine, id: 'mconn_fedcba9876543210fedcba9876543210', name: 'Other' };
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...onPlan, model_connections: [mine, other] }),
    );
    render(<TaskComposer />);
    const generic = await screen.findByRole('region', { name: 'Your own subscription' });
    expect(generic).toHaveTextContent('not on a model connection.');
    fireEvent.click(
      within(generic).getByRole('button', { name: 'Use a model connection instead' }),
    );
    expect(screen.queryByRole('region', { name: 'Your own subscription' })).toBeNull();
  });

  it('offers no way in where no agent runs on a plan', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        runtimes: ['claude-code', 'codex'],
        sign_in_only_runtimes: [],
        subscription_sources: [],
      }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    expect(options('Agent')).toEqual(['Claude Code', 'Codex']);
    expect(screen.queryByRole('button', { name: USE })).toBeNull();
  });
});
