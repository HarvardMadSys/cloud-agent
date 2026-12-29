// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentConfigApi } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getSubscriptionState } from '@/lib/api/subscriptionLogins';
import { getUserProfile } from '@/lib/api/userProfile';

import { TaskComposer } from './TaskComposer';
import { composerDraftStorageKey } from './useComposerDraft';
import { agentConfig, undeclaredEfforts } from '@/test/connectionConfig';
import { chooseIn, chosen, composerChoices, composerControl } from '@/test/runSettings';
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
vi.mock('@/lib/api/subscriptionLogins', () => ({ getSubscriptionState: vi.fn() }));
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

const CONNECTION = 'mconn_0123456789abcdef0123456789abcdef';
/** The way back names the owner's one connection. */
const LEAVE = 'Use My provider instead';
const HINT = 'Sign in per task';
const CLAUDE = 'Task account · Claude · Sign in per task';
const GROK = 'Task account · Grok · Sign in per task';

function openAccount() {
  fireEvent.click(screen.getByRole('button', { name: /^Task account ·/ }));
  return within(screen.getByRole('menu', { name: 'Task account' }));
}

function expectLeave() {
  expect(openAccount().getByRole('menuitem', { name: new RegExp(LEAVE) })).toBeVisible();
  close();
}

function expectConnection() {
  expect(
    screen.getByRole('button', { name: /^Task account · (?:My provider|Model connection)/ }),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
}

const EACH =
  'Per-task sign-in: to follow vendor terms, credentials stay in each task’s sandbox memory only. Sign in after you send.';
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

async function chooseRepository({ withPlans = true } = {}) {
  fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
  const dialog = await screen.findByRole('dialog', { name: 'Project' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
  await screen.findByLabelText('Branch');
  // The account control downloads independently of the project and branch controls.
  if (withPlans) await screen.findByRole('button', { name: /^Task account ·/ });
}

function savedDraft(): Record<string, unknown> {
  const stored = JSON.parse(localStorage.getItem(composerDraftStorageKey('alice', 'new-task'))!);
  return JSON.parse(stored.value);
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
  vi.mocked(getSubscriptionState).mockReset().mockResolvedValue({ kept: [], snapshots: [] });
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

describe('TaskComposer own-subscription mode', () => {
  it('offers an owner’s own plan as a section of the Model list, runs an agent on it once chosen there, and keeps the choice in the draft', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    expect(options('Agent')).toEqual([
      'Claude Code Anthropic’s coding agent',
      'Codex OpenAI’s coding agent',
      'Grok Build xAI’s coding agent · Runs only on your own Grok plan · Per-task sign-in',
    ]);
    expect(modelSections()).toEqual([
      [OWN, 'sonnet-5'],
      ['Your Claude plan', 'opus'],
    ]);
    expect(chosen('Model')).toHaveAccessibleName('sonnet-5');
    close();
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
    expect(screen.queryByRole('button', { name: 'Run on your own subscription' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Your own subscription' })).toBeNull();

    fireEvent.click(composerControl('Model'));
    const plan = screen.getByRole('group', { name: 'Your Claude plan' });
    expect(plan).toHaveAccessibleDescription(EACH);
    expect(within(plan).getByText('Per-task sign-in')).toBeVisible();
    expect(within(plan).getByText(EACH)).not.toBeVisible();
    expect(within(plan).getByRole('option', { name: 'opus' })).toHaveAttribute('title', EACH);
    fireEvent.click(screen.getByRole('option', { name: 'opus' }));
    expect(chosen('Model')).toHaveAccessibleName('opus');
    expect(composerControl('Model')).toHaveFocus();
    close();
    expect(screen.getByRole('button', { name: CLAUDE })).toBeVisible();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(new RegExp(HINT));
    expect(screen.queryByText(/After you send/)).toBeNull();
    expect(screen.queryByRole('button', { name: LEAVE })).toBeNull();
    const account = openAccount();
    expect(account.getByText(/Sign in after you run this task/)).toBeVisible();
    expect(account.getByRole('menuitem', { name: new RegExp(LEAVE) })).toHaveTextContent(
      'Claude Code · sonnet-5',
    );
    expect(account.getByRole('menuitem', { name: 'Manage subscriptions' })).toHaveAttribute(
      'href',
      '/settings/models#settings-subscriptions',
    );
    close();
    expect(screen.getByRole('button', { name: CLAUDE })).toHaveFocus();
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'subscription' }));

    choose('Agent', 'Grok Build');
    expect(screen.getByRole('button', { name: GROK })).toBeVisible();
    // The Claude plan's model cannot run with Grok Build: it stays, marked, and holds Run.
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
    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [{ runtime: 'grok', agent: 'Grok Build', account: 'Grok' }],
      snapshots: [],
    });
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7');
    expect(await screen.findByRole('button', { name: 'Task account · Grok' })).toBeVisible();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(/Signed in to Grok/);
    expect(openAccount().getByRole('menuitem', { name: 'Sign in again' })).toBeVisible();
    close();
    expect(screen.queryByRole('button', { name: /^About/ })).toBeNull();
    choose('Agent', 'Claude Code');
    choose('Model', 'opus');
    expect(screen.getByRole('button', { name: CLAUDE })).toBeVisible();
    expect(getSubscriptionState).toHaveBeenCalledOnce();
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

  it('gives each mode back the agent and model it showed, from the account or model menu', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Codex');
    choose('Model', 'gpt-6');
    choose('Agent', 'Grok Build');
    choose('Model', 'grok-4.7');
    const change = openAccount().getByRole('menuitem', { name: new RegExp(LEAVE) });
    expect(change).toHaveTextContent('Codex · gpt-6');
    fireEvent.click(change);
    expectConnection();
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
    expect(chosen('Agent')).toHaveAccessibleName('Codex');
    expect(chosen('Model')).toHaveAccessibleName('gpt-6');
    expect(composerControl('Model')).toHaveFocus();
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'models', runtime: 'codex' }));
    choose('Agent', 'Grok Build');
    expect(chosen('Model')).toHaveAccessibleName('grok-4.7');
    close();

    choose('Agent', 'Claude Code');
    choose('Model', 'opus');
    expectLeave();
    choose('Model', 'sonnet-5');
    expectConnection();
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
    expect(await screen.findByRole('button', { name: GROK })).toBeVisible();
    expectLeave();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(new RegExp(HINT));
    await waitFor(() => expect(chosen('Agent')).toHaveAccessibleName('Grok Build'));
    expect(chosen('Model')).toHaveAccessibleName('grok-4.7');
  });

  it('asks for a connection while only a plan could run, until a plan’s model is chosen', async () => {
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
    expect(await screen.findByRole('button', { name: CLAUDE })).toBeVisible();
  });

  it('opens in the mode an owner’s default model runs in, and names what the way back runs on, or a model connection where no one name does', async () => {
    const onPlan = { default_model: 'opus', default_model_connection_id: 'sub_claude-code' };
    vi.mocked(getAgentConfig).mockResolvedValue(config(onPlan));
    const { unmount } = render(<TaskComposer />);
    expect(await screen.findByRole('button', { name: CLAUDE })).toBeVisible();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(new RegExp(HINT));
    expectLeave();
    await chooseRepository();
    expect(chosen('Model')).toHaveAccessibleName('opus');
    unmount();

    const [mine] = config().model_connections;
    const other = { ...mine, id: 'mconn_fedcba9876543210fedcba9876543210', name: 'Other' };
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ ...onPlan, model_connections: [mine, other] }),
    );
    render(<TaskComposer />);
    expect(await screen.findByRole('button', { name: CLAUDE })).toBeVisible();
    fireEvent.click(
      openAccount().getByRole('menuitem', { name: /^Use a model connection instead/ }),
    );
    expect(composerControl('Model')).toHaveFocus();
    close();
    expect(screen.queryByText('Your Claude plan')).toBeNull();
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
  });

  it('opens on the agent whose plan the owner’s default model runs on', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ default_model: 'grok-4.7', default_model_connection_id: 'sub_grok' }),
    );
    render(<TaskComposer />);
    // Claude Code runs on a plan too, and is listed first.
    expect(await screen.findByRole('button', { name: GROK })).toBeVisible();
    await chooseRepository();
    expect(chosen('Agent')).toHaveAccessibleName('Grok Build');
    expect(chosen('Model')).toHaveAccessibleName('grok-4.7');
  });

  it('stays in the mode an agent moved it to, in the draft too', async () => {
    render(<TaskComposer />);
    await chooseRepository();
    choose('Model', 'opus');
    expectLeave();
    choose('Agent', 'Codex');
    expectConnection();
    await waitFor(() => expect(savedDraft()).toMatchObject({ mode: 'models', runtime: 'codex' }));
    choose('Agent', 'Claude Code');
    expectConnection();
    expect(chosen('Model')).toHaveAccessibleName('sonnet-5');
    // Only a plan runs Grok Build: choosing it enters the plans, as choosing a
    // plan's model does, and Claude Code stays on its plan afterwards.
    choose('Agent', 'Grok Build');
    await waitFor(() =>
      expect(savedDraft()).toMatchObject({ mode: 'subscription', runtime: 'grok' }),
    );
    choose('Agent', 'Claude Code');
    expect(screen.getByRole('button', { name: CLAUDE })).toBeVisible();
    expect(chosen('Model')).toHaveAccessibleName('opus');
  });

  it('shows the agent where only a plan runs any, with no way back to offer', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ runtimes: ['grok'] }));
    render(<TaskComposer />);
    await chooseRepository();
    expect(chosen('Agent')).toHaveAccessibleName('Grok Build');
    close();
    expect(screen.getByRole('button', { name: GROK })).toBeVisible();
    expect(openAccount().queryByRole('menuitem', { name: /instead/ })).toBeNull();
    close();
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

  it('keeps the repository read status in the project picker beside the task account', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({ repos_incomplete: true, repos_reading: true }),
    );
    render(<TaskComposer />);
    await screen.findByRole('button', { name: /^Task account ·/ });
    fireEvent.click(screen.getByRole('button', { name: /^Project:/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Project' });
    expect(dialog).toHaveTextContent('Still reading your repositories…');
    fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
    expect(await screen.findByLabelText('Branch')).toBeVisible();
    expectConnection();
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
    await chooseRepository({ withPlans: false });
    expect(options('Agent')).toEqual([
      'Claude Code Anthropic’s coding agent',
      'Codex OpenAI’s coding agent',
    ]);
    expect(modelSections()).toEqual([[OWN, 'sonnet-5']]);
    expect(screen.queryByRole('button', { name: /^Task account/ })).toBeNull();
    // The project stays under the box, as where plans are offered.
    const box = document.querySelector('.ui-composer')!;
    expect(box).not.toContainElement(screen.getByRole('button', { name: /^Project:/ }));
    expect(screen.queryByText(/your own plan|Your Claude plan/)).toBeNull();
    expect(getSubscriptionState).not.toHaveBeenCalled();
  });

  it('adds the quota warning to a saved plan without a second sign-in read', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(config({ kept_sign_in_runtimes: ['grok'] }));
    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [{ runtime: 'grok', agent: 'Grok Build', account: 'Grok' }],
      snapshots: [
        {
          runtime: 'grok',
          account_label: null,
          plan_tier: null,
          updated_at: new Date().toISOString(),
          windows: [
            {
              id: '5h',
              label: '5h',
              used_percent: 85,
              status: 'warning',
              resets_at: new Date(Date.now() + 3_600_000).toISOString(),
            },
          ],
        },
      ],
    });
    render(<TaskComposer />);
    await chooseRepository();
    choose('Agent', 'Grok Build');
    fireEvent.click(composerControl('Model'));
    const group = screen.getByRole('group', { name: 'Your Grok plan' });
    await waitFor(() => expect(group).toHaveAccessibleDescription(/Signed in.*15% left/));
    expect(getSubscriptionState).toHaveBeenCalledOnce();
  });

  it('says whether the owner is signed in to a plan whose sign-in is kept, before the task starts', async () => {
    const grokKept = config({ kept_sign_in_runtimes: ['grok'] });
    vi.mocked(getAgentConfig).mockResolvedValue(grokKept);
    const { unmount } = render(<TaskComposer />);
    await chooseRepository();
    await waitFor(() => expect(getSubscriptionState).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(options('Agent')).toContain(
        'Grok Build xAI’s coding agent · Runs only on your own Grok plan · Sign in',
      ),
    );
    choose('Agent', 'Grok Build');
    fireEvent.click(composerControl('Model'));
    const once =
      'Sign in once here or in a task’s Terminal tab. Your later tasks then start signed in.';
    const grokGroup = screen.getByRole('group', { name: 'Your Grok plan' });
    expect(grokGroup).toHaveAccessibleDescription(once);
    expect(within(grokGroup).getByRole('button', { name: 'Sign in to Grok' })).toBeVisible();
    close();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(new RegExp('Sign in to Grok'));
    expect(screen.getByRole('button', { name: 'Sign in to Grok' })).toBeVisible();
    expect(openAccount().getByText(once)).toBeVisible();
    close();
    unmount();

    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [{ runtime: 'grok', agent: 'Grok Build', account: 'Grok' }],
      snapshots: [],
    });
    vi.mocked(getAgentConfig).mockResolvedValue(config({ kept_sign_in_runtimes: ['grok'] }));
    render(<TaskComposer />);
    await chooseRepository();
    await waitFor(() =>
      expect(options('Agent')).toContain(
        'Grok Build xAI’s coding agent · Runs only on your own Grok plan · Signed in',
      ),
    );
    choose('Agent', 'Grok Build');
    const kept = 'Signed in: your tasks start with the sign-in kept from an earlier sign-in.';
    fireEvent.click(composerControl('Model'));
    expect(screen.getByRole('group', { name: 'Your Grok plan' })).toHaveAccessibleDescription(kept);
    close();
    expect(screen.getByRole('textbox')).toHaveAccessibleDescription(
      new RegExp('Signed in to Grok'),
    );
    expect(screen.queryByText(new RegExp(HINT))).toBeNull();
  });
});
