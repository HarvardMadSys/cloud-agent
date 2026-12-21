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
import { chooseIn, chosen, composerChoices, composerControl } from '@/test/runSettings';

// An agent may run on its owner's own plan with its vendor instead of a model
// connection. The composer keeps that an explicit choice: the plan's models
// are a section of the Model list, an agent only a plan runs says so on its
// segment, and while the agent runs on a plan a badge beside the Model
// control names it, with the way back, and a line under the controls says
// whether the owner is signed in and, if not, how the task signs in. Nothing
// about it is drawn above the composer.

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
/** The way back names the owner's one connection. */
const LEAVE = 'Use My provider instead';
/** How a task on a plan signs in, once the owner sends. */
const HINT = 'You sign in to';
/** A plan's state under its heading: Claude Code's sign-in is never kept. */
const EACH =
  'Sign in to use: you sign in before Claude Code starts, in the task’s Terminal tab. Each task signs in on its own.';
const OWN = 'Your connection · My provider';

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

/** Puts the run settings panel away, as Escape does. */
function close() {
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
}

/** Each segment's label, and what it says on hover. */
function options(label: 'Agent' | 'Reasoning'): string[] {
  const listed = composerChoices(label).map((radio) => {
    const segment = radio.closest('label')!;
    return [segment.querySelector('span')!.textContent, segment.title].filter(Boolean).join(' ');
  });
  close();
  return listed;
}

/** The Model list's options by the section they are in; `''` for none. */
function modelSections(): [string, string][] {
  fireEvent.click(composerControl('Model'));
  const listed = screen.getAllByRole('option').map((option): [string, string] => {
    const group = option.closest('[role="group"]');
    const heading = group?.getAttribute('aria-labelledby');
    return [heading ? document.getElementById(heading)!.textContent! : '', option.textContent!];
  });
  close();
  return listed;
}

/** Chooses in the run settings panel, then puts it away, as an owner done choosing does. */
function choose(label: 'Agent' | 'Model', option: string) {
  chooseIn(label, option);
  close();
}

async function chooseRepository() {
  fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
  const dialog = await screen.findByRole('dialog', { name: 'Project' });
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
  it('offers an owner’s own plan as a section of the Model list, runs an agent on it once chosen there, and keeps the choice in the draft', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    // Every agent is a segment, with who makes it on hover; one only a plan
    // runs says so, and that it is not signed in yet.
    expect(options('Agent')).toEqual([
      'Claude Code Anthropic’s coding agent',
      'Codex OpenAI’s coding agent',
      'Grok Build xAI’s coding agent · Runs only on your own Grok plan · Sign in to use',
    ]);
    expect(modelSections()).toEqual([
      [OWN, 'sonnet-5'],
      ['Your Claude plan', 'opus'],
    ]);
    // On a connection until the owner chooses otherwise: no badge, no line.
    expect(chosen('Model')).toHaveAccessibleName('sonnet-5');
    close();
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run on your own subscription' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Your own subscription' })).toBeNull();

    // The section says beside its label that the owner is not signed in, and
    // where the sign-in happens on hover over it and its models. Claude
    // Code's sign-in is never kept.
    fireEvent.click(composerControl('Model'));
    const plan = screen.getByRole('group', { name: 'Your Claude plan' });
    expect(plan).toHaveAccessibleDescription(EACH);
    expect(within(plan).getByText('Sign in to use')).toBeVisible();
    expect(within(plan).getByText(EACH)).not.toBeVisible();
    expect(within(plan).getByRole('option', { name: 'opus' })).toHaveAttribute('title', EACH);
    fireEvent.click(screen.getByRole('option', { name: 'opus' }));
    expect(chosen('Model')).toHaveAccessibleName('opus');
    expect(composerControl('Model')).toHaveFocus();
    close();
    expect(screen.getByText('Your Claude plan')).toBeVisible();
    expect(screen.getByRole('button', { name: LEAVE })).toBeVisible();
    expect(screen.getByText(new RegExp(HINT))).toBeVisible();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(new RegExp(HINT));
    expect(screen.getByText(new RegExp(HINT))).toHaveTextContent(
      'You sign in to Claude before Claude Code starts',
    );
    expect(screen.getByText(new RegExp(HINT))).toHaveTextContent('Each task signs in on its own.');
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'subscription' }));

    choose('Agent', 'Grok Build');
    expect(screen.getByText('Your Grok plan')).toBeVisible();
    // The Claude plan's model cannot run with Grok Build: it stays on screen,
    // marked, and holds Run; nothing is picked for the owner instead. It is
    // not under a heading, which would offer the Claude plan here.
    const kept = 'opus · your Claude plan (unavailable)';
    expect(chosen('Model')).toHaveAccessibleName(kept);
    expect(modelSections()).toEqual([
      ['', kept],
      ['Your Grok plan', 'grok-4.7'],
    ]);
    choose('Model', 'grok-4.7');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'On my own plan' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      runtime: 'grok',
      model: 'grok-4.7',
      model_connection_id: 'sub_grok',
    });
  });

  it('says a task on a kept sign-in starts signed in', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ kept_sign_in_runtimes: ['grok'] }));
    vi.mocked(listKeptSignIns).mockResolvedValue([
      { runtime: 'grok', agent: 'Grok Build', account: 'Grok', kept_at: '2026-12-20T00:00:00Z' },
    ]);
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7');
    expect(
      await screen.findByText(/Your Grok sign-in for Grok Build is kept for your tasks/),
    ).toBeVisible();
    // Claude Code's sign-in is never kept: nothing is asked of the list for it.
    choose('Agent', 'Claude Code');
    choose('Model', 'opus');
    expect(screen.getByText(new RegExp(HINT))).toHaveTextContent(
      'You sign in to Claude before Claude Code starts',
    );
    expect(listKeptSignIns).toHaveBeenCalledOnce();
  });

  it('keeps the reasoning control on a plan at Auto, and says why', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Model', 'opus');
    expect(chosen('Reasoning')).toHaveAccessibleName('Auto');
    expect(screen.getByText('Auto only')).toBeVisible();
    expect(
      screen.getByText(
        'On your own plan, this model runs at Auto: the agent chooses its own reasoning level.',
      ),
    ).toBeInTheDocument();
    expect(options('Reasoning')).toEqual(['Auto']);
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'On my own plan' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).not.toHaveProperty('reasoning_effort');
  });

  it('gives each mode back the agent and model it showed, from the badge or the menu', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    choose('Model', 'gpt-6');
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7');
    fireEvent.click(screen.getByRole('button', { name: LEAVE }));
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
    expect(chosen('Agent')).toHaveAccessibleName('Codex');
    expect(chosen('Model')).toHaveAccessibleName('gpt-6');
    // The badge went with the click, so focus goes to what it changed.
    expect(composerControl('Model')).toHaveFocus();
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'models', runtime: 'codex' }));
    choose('Agent', 'Grok Build');
    expect(chosen('Model')).toHaveAccessibleName('grok-4.7');
    close();

    // Choosing a connection's model is the other way back.
    choose('Agent', 'Claude Code');
    choose('Model', 'opus');
    expect(screen.getByRole('button', { name: LEAVE })).toBeVisible();
    choose('Model', 'sonnet-5');
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    await waitFor(() =>
      expect(savedDraft()).toMatchObject({ mode: 'models', chosenModel: 'sonnet-5' }),
    );
  });

  it('comes back in the mode a draft was in, and shows it', async () => {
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
    expect(await screen.findByText('Your Grok plan')).toBeVisible();
    expect(screen.getByRole('button', { name: LEAVE })).toBeVisible();
    expect(screen.getByText(new RegExp(HINT))).toBeVisible();
    await waitFor(() => expect(chosen('Agent')).toHaveAccessibleName('Grok Build'));
    expect(chosen('Model')).toHaveAccessibleName('grok-4.7');
  });

  it('asks for a connection while only a plan could run, until a plan’s model is chosen', async () => {
    // `/config` counts no plan toward a connection: one is asked for.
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
    expect(modelSections()).toEqual([['Your Claude plan', 'opus']]);
    choose('Model', 'opus');
    expect(screen.queryByText('Connect your model to start a task')).toBeNull();
    expect(screen.getByText('Your Claude plan')).toBeVisible();
  });

  it('opens in the mode an owner’s default model runs in, names what the other mode runs on, and says a model connection where no one name does', async () => {
    const onPlan = { default_model: 'opus', default_model_connection_id: 'sub_claude-code' };
    vi.mocked(getAgentConfig).mockResolvedValue(config(onPlan));
    const { unmount } = render(<TaskComposer />);
    expect(await screen.findByText('Your Claude plan')).toBeVisible();
    expect(screen.getByText(new RegExp(HINT))).toHaveTextContent('not on My provider.');
    expect(screen.getByRole('button', { name: LEAVE })).toBeVisible();
    await chooseRepository();
    expect(chosen('Model')).toHaveAccessibleName('opus');
    unmount();

    const [mine] = config().model_connections;
    const other = { ...mine, id: 'mconn_fedcba9876543210fedcba9876543210', name: 'Other' };
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...onPlan, model_connections: [mine, other] }),
    );
    render(<TaskComposer />);
    expect(await screen.findByText(new RegExp(HINT))).toHaveTextContent(
      'not on a model connection.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Use a model connection instead' }));
    // The way back opens the run settings on the connection's models.
    expect(composerControl('Model')).toHaveFocus();
    close();
    expect(screen.queryByText('Your Claude plan')).toBeNull();
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
  });

  it('stays in the mode an agent moved it to, in the draft too', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Model', 'opus');
    expect(screen.getByRole('button', { name: LEAVE })).toBeVisible();
    // No plan runs Codex here: choosing it leaves the Claude plan.
    choose('Agent', 'Codex');
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'models', runtime: 'codex' }));
    choose('Agent', 'Claude Code');
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    expect(chosen('Model')).toHaveAccessibleName('sonnet-5');
    // Only a plan runs Grok Build: choosing it enters the plans, as choosing a
    // plan's model does, and Claude Code stays on its plan afterwards.
    choose('Agent', 'Grok Build');
    await waitFor(() =>
      expect(savedDraft()).toMatchObject({ mode: 'subscription', runtime: 'grok' }),
    );
    choose('Agent', 'Claude Code');
    expect(screen.getByText('Your Claude plan')).toBeVisible();
    expect(chosen('Model')).toHaveAccessibleName('opus');
  });

  it('shows the agent where only a plan runs any, with no way back to offer', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ runtimes: ['grok'] }));
    render(<TaskComposer />);
    await chooseRepository();
    expect(chosen('Agent')).toHaveAccessibleName('Grok Build');
    close();
    expect(screen.getByText('Your Grok plan')).toBeVisible();
    // No agent runs on a connection, so the badge has no button that would do nothing.
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    choose('Model', 'grok-4.7');
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'On my own plan' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
    await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
    expect(vi.mocked(createAgentJob).mock.calls[0][0]).toMatchObject({
      runtime: 'grok',
      model_connection_id: 'sub_grok',
    });
  });

  it('offers no plan where no agent runs on one', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        runtimes: ['claude-code', 'codex'],
        sign_in_only_runtimes: [],
        subscription_sources: [],
      }),
    );
    render(<TaskComposer />);
    await chooseRepository();
    expect(options('Agent')).toEqual([
      'Claude Code Anthropic’s coding agent',
      'Codex OpenAI’s coding agent',
    ]);
    expect(modelSections()).toEqual([[OWN, 'sonnet-5']]);
    expect(screen.queryByText(/your own plan|Your Claude plan/)).toBeNull();
    expect(listKeptSignIns).not.toHaveBeenCalled();
  });

  it('says whether the owner is signed in to a plan whose sign-in is kept, before the task starts', async () => {
    const grokKept = config({ kept_sign_in_runtimes: ['grok'] });
    vi.mocked(getAgentConfig).mockResolvedValue(grokKept);
    // Nothing kept yet: the first task asks, later ones start signed in.
    const { unmount } = render(<TaskComposer />);
    await chooseRepository();
    await waitFor(() => expect(listKeptSignIns).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(options('Agent')).toContain(
        'Grok Build xAI’s coding agent · Runs only on your own Grok plan · Sign in to use',
      ),
    );
    choose('Agent', 'Grok Build');
    fireEvent.click(composerControl('Model'));
    const once =
      'Sign in to use: you sign in before Grok Build starts, in the task’s Terminal tab. Your later tasks then start signed in.';
    expect(screen.getByRole('group', { name: 'Your Grok plan' })).toHaveAccessibleDescription(once);
    close();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(
      new RegExp(
        'You sign in to Grok before Grok Build starts: .* Your later tasks then start signed in.',
      ),
    );
    unmount();

    // Kept from an earlier task: this one starts signed in, and Run says so.
    vi.mocked(listKeptSignIns).mockResolvedValue([
      { runtime: 'grok', agent: 'Grok Build', account: 'Grok', kept_at: '2026-12-19T10:00:00Z' },
    ]);
    vi.mocked(getAgentConfig).mockResolvedValue(config({ kept_sign_in_runtimes: ['grok'] }));
    render(<TaskComposer />);
    await chooseRepository();
    await waitFor(() =>
      expect(options('Agent')).toContain(
        'Grok Build xAI’s coding agent · Runs only on your own Grok plan · Signed in',
      ),
    );
    choose('Agent', 'Grok Build');
    const kept = 'Signed in: your tasks start with the sign-in kept from an earlier task.';
    fireEvent.click(composerControl('Model'));
    expect(screen.getByRole('group', { name: 'Your Grok plan' })).toHaveAccessibleDescription(kept);
    close();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(
      new RegExp('Your Grok sign-in for Grok Build is kept for your tasks'),
    );
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
  });
});
