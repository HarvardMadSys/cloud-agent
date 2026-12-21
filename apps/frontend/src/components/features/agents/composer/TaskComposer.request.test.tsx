// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import { uploadAttachment } from '@/lib/api/attachments';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { getMcpConnectionCapabilities, listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers, type SshServerApi } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { agentConfig } from '@/test/connectionConfig';
import { composerControl } from '@/test/runSettings';

import { keysHintStorageKey } from './keysHint';
import { TaskComposer } from './TaskComposer';

// The exact create request a new task sends, byte for byte, for each kind of
// choice the composer holds: where it runs, the branch, the environment, the
// skills, uploads, MCP servers, SSH servers, plugins, the reasoning level, and
// a plain Run or `/goal`. Each case drives the composer as a person would and
// compares the serialized body, so a change in a value, a key that appears or
// goes, or the order of the keys fails it.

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
vi.mock('@/lib/api/attachments', () => ({ uploadAttachment: vi.fn(), deleteAttachment: vi.fn() }));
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

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/repository'],
    runtimes: ['claude-code'],
    mcp_runtimes: ['claude-code'],
    plugin_runtimes: ['claude-code'],
    default_model: 'model-a',
    default_model_connection_id: CONNECTION,
    model_connections_enabled: true,
    model_connections: [
      {
        id: CONNECTION,
        name: 'Mine',
        models: ['model-a'],
        model_runtimes: { 'model-a': ['claude-code'] },
        model_efforts: {
          'model-a': { 'claude-code': { status: 'supported', levels: ['high'] } },
        },
      },
    ],
    github_connected: true,
    github_install_url: null,
    ...overrides,
  });
}

function environment(overrides: Partial<EnvironmentConfig> = {}): EnvironmentConfig {
  return {
    id: null,
    name: 'Global',
    repo: null,
    revision: 0,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
    ...overrides,
  };
}

function skill(id: number, name: string) {
  return {
    id,
    name,
    description: '',
    revision: 1,
    source: 'created' as const,
    source_url: null,
    source_revision: null,
    default_enabled: true,
    created_at: '',
    updated_at: '',
  };
}

function sshServer(): SshServerApi {
  return {
    id: 'srv-ready',
    name: 'gpu',
    username: 'ubuntu',
    address: 'gpu.example.org',
    pinned_address: '93.184.216.34',
    port: 22,
    status: 'ready',
  } as SshServerApi;
}

function mcpConnection() {
  return {
    id: 1,
    label: 'Notion',
    template: null,
    transport: 'streamable-http',
    location: 'remote',
    url: null,
    argv: [],
    auth_kind: 'oauth',
    status: 'active',
    enabled: true,
    error_kind: 'none',
    error_detail: null,
    account_label: null,
    has_credential: true,
    secret_hint: null,
    expires_at: null,
    config_revision: 1,
    authorization_epoch: 1,
    capability_revision: 1,
    server_name: 'notion',
    server_version: '1.0.0',
    protocol_version: '2025-06-18',
    tool_count: 1,
    resource_count: 0,
    prompt_count: 0,
    support: {},
    created_at: null,
    updated_at: null,
  } as never;
}

/** What the composer holds when Run is pressed; anything left out is untouched. */
interface Choices {
  /** A scratch workspace, a repository, or a repository whose branch list failed. */
  where: 'scratch' | 'repository' | 'repositoryWithoutBranches';
  /** The repository's default environment, or "No environment". */
  environment?: 'default' | 'none';
  /** Left at the account defaults, every skill switched off, or one of two. */
  skills?: 'defaults' | 'none' | 'one';
  attachment?: boolean;
  mcp?: boolean;
  ssh?: boolean;
  plugin?: boolean;
  /** "High" in the Reasoning control instead of Auto. */
  effort?: boolean;
  /** `/goal <objective>` in the box instead of a plain task. */
  goal?: boolean;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  navigation.push.mockReset();
  vi.mocked(getInsights).mockReset().mockRejectedValue(new Error('No insights'));
  vi.mocked(getUserProfile).mockReset().mockRejectedValue(new Error('No profile'));
  vi.mocked(getAgentConfig).mockReset();
  vi.mocked(listRepoBranches).mockReset();
  vi.mocked(listEnvironments).mockReset();
  vi.mocked(getGlobalEnvironment)
    .mockReset()
    .mockResolvedValue(environment({ revision: 3 }));
  vi.mocked(listSkills)
    .mockReset()
    .mockResolvedValue([skill(9, 'Review'), skill(10, 'Tests')]);
  vi.mocked(listMcpConnections)
    .mockReset()
    .mockResolvedValue({ connections: [mcpConnection()], templates: [] });
  vi.mocked(getMcpConnectionCapabilities)
    .mockReset()
    .mockResolvedValue([
      { kind: 'tool', name: 'search_pages', description: '', input_schema: {}, annotations: {} },
    ]);
  vi.mocked(listSshServers)
    .mockReset()
    .mockResolvedValue({
      configured: true,
      servers: [sshServer()],
    });
  vi.mocked(uploadAttachment)
    .mockReset()
    .mockImplementation(async (file, path) => ({
      id: 41,
      path: path ?? file.name,
      size_bytes: file.size,
      content_type: 'text/plain',
    }));
  vi.mocked(createAgentJob)
    .mockReset()
    .mockResolvedValue({ id: 'new-job' } as AgentJobApi);
});
afterEach(cleanup);

function plusButton() {
  return screen.getByRole('button', { name: 'Add to message' });
}

async function openPlusMenu() {
  await waitFor(() => expect(plusButton()).toBeEnabled());
  fireEvent.click(plusButton());
  return screen.findByRole('menu');
}

function closePlusMenu() {
  if (plusButton().getAttribute('aria-expanded') === 'true') fireEvent.click(plusButton());
}

async function chooseRepository(branches: boolean) {
  fireEvent.click(await screen.findByRole('button', { name: /^Project:/ }));
  const dialog = await screen.findByRole('dialog', { name: 'Project' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'owner/repository' }));
  if (branches) {
    await screen.findByLabelText('Branch');
  } else {
    // The failed list leaves no branch to pick, and the request names none.
    await waitFor(() => expect(listRepoBranches).toHaveBeenCalledWith('owner/repository'));
    await act(async () => {});
  }
}

async function chooseNoEnvironment() {
  const menu = await openPlusMenu();
  fireEvent.click(within(menu).getByRole('menuitem', { name: /Environment/ }));
  const dialog = screen.getByRole('dialog', { name: 'Environment' });
  fireEvent.click(await within(dialog).findByRole('radio', { name: /No environment/ }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
}

async function chooseSkills(which: 'none' | 'one') {
  const menu = await openPlusMenu();
  fireEvent.click(await within(menu).findByRole('menuitem', { name: /Skills/ }));
  const switches = await screen.findAllByRole('switch');
  fireEvent.click(switches[0]);
  if (which === 'none') fireEvent.click(switches[1]);
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull());
}

async function attachFile(container: HTMLElement) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
  await act(async () => {
    fireEvent.change(input, { target: { files: [new File(['notes'], 'notes.md')] } });
  });
  expect(await screen.findByText('notes.md')).toBeInTheDocument();
}

async function turnOnSwitch(item: RegExp, name: string) {
  const menu = await openPlusMenu();
  fireEvent.click(await within(menu).findByRole('menuitem', { name: item }));
  fireEvent.click(await screen.findByRole('switch', { name }));
  await waitFor(() => expect(screen.getByRole('switch', { name })).toBeChecked());
  closePlusMenu();
}

async function addPlugin() {
  const menu = await openPlusMenu();
  fireEvent.click(within(menu).getByRole('menuitem', { name: /Plugins/ }));
  await screen.findByRole('button', { name: 'Done' });
  const dialog = within(screen.getByRole('dialog', { name: 'Plugins' }));
  fireEvent.change(dialog.getByLabelText('Plugin'), {
    target: { value: 'code-review@claude-plugins-official' },
  });
  fireEvent.change(dialog.getByLabelText(/Marketplace source/), {
    target: { value: 'anthropics/claude-plugins-official' },
  });
  fireEvent.click(dialog.getByRole('button', { name: 'Add plugin' }));
  fireEvent.click(dialog.getByRole('button', { name: 'Done' }));
}

function chooseHighEffort() {
  fireEvent.click(composerControl('Reasoning'));
  fireEvent.click(screen.getByRole('option', { name: 'High' }));
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
}

/** Drives the composer to `choices`, presses Run, and returns the body it sent. */
async function sentBody(choices: Choices): Promise<string> {
  const scratch = choices.where === 'scratch';
  vi.mocked(getAgentConfig).mockResolvedValue(
    scratch ? config({ repos: [], github_connected: false }) : config(),
  );
  if (choices.where === 'repositoryWithoutBranches') {
    vi.mocked(listRepoBranches).mockRejectedValue(new Error('No branches'));
  } else {
    vi.mocked(listRepoBranches).mockResolvedValue({ default: 'dev', branches: ['main', 'dev'] });
  }
  const globals = environment({ revision: 2 });
  vi.mocked(listEnvironments).mockResolvedValue({
    globals,
    environments: [
      {
        ...globals,
        id: 'env',
        name: 'Development',
        repo: 'owner/repository',
        revision: 4,
        is_default: true,
      },
    ],
  });
  const view = render(<TaskComposer />);
  if (scratch) {
    expect(await screen.findByRole('button', { name: 'Project: Scratch' })).toBeInTheDocument();
  } else {
    await chooseRepository(choices.where === 'repository');
  }
  if (choices.environment === 'none') await chooseNoEnvironment();
  if (choices.skills === 'none' || choices.skills === 'one') await chooseSkills(choices.skills);
  if (choices.attachment) await attachFile(view.container);
  if (choices.mcp) await turnOnSwitch(/MCP/, 'Notion');
  if (choices.ssh) await turnOnSwitch(/SSH/, 'gpu');
  if (choices.plugin) await addPlugin();
  if (choices.effort) chooseHighEffort();
  fireEvent.change(screen.getByRole('textbox', { name: 'What should the agent do?' }), {
    target: { value: choices.goal ? '/goal  Ship the release ' : '  Ship the release ' },
  });
  await waitFor(() => expect(screen.getByRole('button', { name: /^Run/ })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: /^Run/ }));
  await waitFor(() => expect(createAgentJob).toHaveBeenCalledTimes(1));
  expect(vi.mocked(createAgentJob).mock.calls[0][1]).toEqual({ account: 'alice' });
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  return JSON.stringify(vi.mocked(createAgentJob).mock.calls[0][0]);
}

// The serialized body, one key (or run of keys that always go together) per
// argument, in the order the request sends them.
function body(...fields: string[]): string {
  return `{${fields.join(',')}}`;
}

const SCRATCH = '"repo":null';
const REPOSITORY = '"repo":"owner/repository"';
const PROMPT = '"task_prompt":"Ship the release"';
const ONE_SKILL = '"skill_ids":[10]';
const NO_SKILLS = '"skill_ids":[]';
const UPLOAD = '"attachment_ids":[41]';
const MCP = '"mcp_bindings":[{"connection_id":1,"tools":{"search_pages":"allow"},"enabled":true}]';
const SSH = '"ssh_server_ids":["srv-ready"]';
const PLUGIN =
  '"plugins":[{"plugin":"code-review@claude-plugins-official","marketplace":"anthropics/claude-plugins-official"}]';
const GOAL = '"goal":{"objective":"Ship the release"}';
const MODEL = `"runtime":"claude-code","model":"model-a","model_connection_id":"${CONNECTION}"`;
const BRANCH = '"base_ref":"dev"';
const SCRATCH_ENVIRONMENT = '"environment_id":null,"environment_revision":0,"global_revision":3';
const DEFAULT_ENVIRONMENT = '"environment_id":"env","environment_revision":4,"global_revision":2';
const NO_ENVIRONMENT = '"environment_id":null,"environment_revision":0,"global_revision":2';
const HIGH = '"reasoning_effort":"high"';

const EVERYTHING = {
  skills: 'one',
  attachment: true,
  mcp: true,
  ssh: true,
  plugin: true,
  effort: true,
} as const;

describe('TaskComposer create request', () => {
  it.each<[string, Choices, string]>([
    [
      'a scratch workspace with nothing else chosen',
      { where: 'scratch' },
      body(SCRATCH, PROMPT, MODEL, SCRATCH_ENVIRONMENT),
    ],
    [
      'a scratch workspace with a goal',
      { where: 'scratch', goal: true },
      body(SCRATCH, PROMPT, GOAL, MODEL, SCRATCH_ENVIRONMENT),
    ],
    [
      'a scratch workspace with everything chosen',
      { where: 'scratch', ...EVERYTHING },
      body(SCRATCH, PROMPT, ONE_SKILL, UPLOAD, MCP, SSH, PLUGIN, MODEL, SCRATCH_ENVIRONMENT, HIGH),
    ],
    [
      'a scratch workspace with everything chosen and a goal',
      { where: 'scratch', ...EVERYTHING, goal: true },
      body(
        SCRATCH,
        PROMPT,
        ONE_SKILL,
        UPLOAD,
        MCP,
        SSH,
        PLUGIN,
        GOAL,
        MODEL,
        SCRATCH_ENVIRONMENT,
        HIGH,
      ),
    ],
    [
      'a repository with nothing else chosen',
      { where: 'repository' },
      body(REPOSITORY, PROMPT, MODEL, BRANCH, DEFAULT_ENVIRONMENT),
    ],
    [
      'a repository with a goal',
      { where: 'repository', goal: true },
      body(REPOSITORY, PROMPT, GOAL, MODEL, BRANCH, DEFAULT_ENVIRONMENT),
    ],
    [
      'a repository with everything chosen',
      { where: 'repository', ...EVERYTHING },
      body(
        REPOSITORY,
        PROMPT,
        ONE_SKILL,
        UPLOAD,
        MCP,
        SSH,
        PLUGIN,
        MODEL,
        BRANCH,
        DEFAULT_ENVIRONMENT,
        HIGH,
      ),
    ],
    [
      'a repository with everything chosen and a goal',
      { where: 'repository', ...EVERYTHING, goal: true },
      body(
        REPOSITORY,
        PROMPT,
        ONE_SKILL,
        UPLOAD,
        MCP,
        SSH,
        PLUGIN,
        GOAL,
        MODEL,
        BRANCH,
        DEFAULT_ENVIRONMENT,
        HIGH,
      ),
    ],
    [
      'a repository with no branch list, no environment and no skills',
      { where: 'repositoryWithoutBranches', environment: 'none', skills: 'none' },
      body(REPOSITORY, PROMPT, NO_SKILLS, MODEL, NO_ENVIRONMENT),
    ],
    [
      'a repository with no environment, no skills and a goal',
      { where: 'repository', environment: 'none', skills: 'none', goal: true },
      body(REPOSITORY, PROMPT, NO_SKILLS, GOAL, MODEL, BRANCH, NO_ENVIRONMENT),
    ],
  ])('sends exactly this for %s', async (_case, choices, expected) => {
    expect(await sentBody(choices)).toBe(expected);
  });

  // The keys hint under the box goes once a few tasks have started from it.
  it('counts each task it starts, a goal’s too, toward the keys hint', async () => {
    await sentBody({ where: 'scratch' });
    expect(localStorage.getItem(keysHintStorageKey('alice'))).toBe('1');
    cleanup();
    vi.mocked(createAgentJob).mockClear();
    await sentBody({ where: 'scratch', goal: true });
    expect(localStorage.getItem(keysHintStorageKey('alice'))).toBe('2');
  });
});
