// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import type { AgentJobApi } from '@/lib/api/agents';
import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { APIError } from '@/lib/utils/errors';
import { agentConfig } from '@/test/connectionConfig';
import { environmentList, globalEnvironment, savedEnvironment } from '@/test/environments';

import { TaskComposer } from './TaskComposer';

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

// What the server holds. It refuses a task that names another version, as `bind_environment` does.
let revision = 3;
let environments = [savedEnvironment({ revision: 4, repo: 'owner/repository', is_default: true })];

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  revision = 3;
  environments = [savedEnvironment({ revision: 4, repo: 'owner/repository', is_default: true })];
  vi.mocked(getInsights).mockRejectedValue(new Error('No insights'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('No profile'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ configured: true, servers: [] });
  vi.mocked(deleteAttachment).mockResolvedValue(undefined);
  vi.mocked(uploadAttachment).mockResolvedValue({ id: 41 } as Awaited<
    ReturnType<typeof uploadAttachment>
  >);
  vi.mocked(listRepoBranches).mockResolvedValue({
    default: 'main',
    branches: ['main'],
    truncated: false,
  });
  vi.mocked(getGlobalEnvironment).mockImplementation(async () => globalEnvironment({ revision }));
  vi.mocked(listEnvironments).mockImplementation(async () =>
    environmentList(globalEnvironment({ revision }), environments),
  );
  vi.mocked(createAgentJob).mockImplementation(async (body) => {
    const named = environments.find((item) => item.id === body.environment_id);
    if (body.environment_id && !named)
      throw new APIError('environment_not_found', 'Environment not found', 404);
    if (
      body.global_revision !== revision ||
      (named && named.revision !== body.environment_revision)
    )
      throw new APIError('environment_changed', 'Environment version changed', 409);
    return { id: 'new-job' } as AgentJobApi;
  });
});
afterEach(cleanup);

const run = () => screen.getByRole('button', { name: /^Run/ });

async function open(repos: string[]) {
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos,
      runtimes: ['claude-code'],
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
            'model-a': { 'claude-code': { status: 'supported', levels: ['high'], reason: '' } },
          },
        },
      ],
      github_connected: repos.length > 0,
      github_install_url: null,
    }),
  );
  const { container } = render(<TaskComposer initialRepo={repos[0]} />);
  const project = repos[0] ?? 'Scratch';
  expect(await screen.findByRole('button', { name: `Project: ${project}` })).toBeInTheDocument();
  await act(async () => {
    fireEvent.change(container.querySelector<HTMLInputElement>('input[type="file"]')!, {
      target: { files: [new File(['notes'], 'notes.md')] },
    });
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'What shall we build?' }), {
    target: { value: 'Ship the release' },
  });
  await waitFor(() => expect(run()).toBeEnabled());
}

function expectMessageKept() {
  expect(screen.getByRole('textbox', { name: 'What shall we build?' })).toHaveValue(
    'Ship the release',
  );
  expect(screen.getByText('notes.md')).toBeInTheDocument();
}

it.each([
  ['the global variables were', [], () => (revision = 4)],
  [
    'the environment was',
    ['owner/repository'],
    () => (environments = [{ ...environments[0], revision: 5 }]),
  ],
])('runs on a second press after %s saved in another tab', async (_, repos, save) => {
  await open(repos);
  save();
  fireEvent.click(run());
  expect(await screen.findByText(/The environment has changed/)).toBeInTheDocument();
  expectMessageKept();
  await waitFor(() => expect(run()).toBeEnabled());
  fireEvent.click(run());
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  expect(createAgentJob).toHaveBeenCalledTimes(2);
  expect(vi.mocked(createAgentJob).mock.calls[1][0].attachment_ids).toEqual([41]);
});

it('says that the chosen environment is gone, and runs only once another choice is made', async () => {
  await open(['owner/repository']);
  environments = [];
  fireEvent.click(run());
  expect(await screen.findByText('Development is no longer available to you.')).toBeInTheDocument();
  expectMessageKept();
  expect(run()).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Choose environment' }));
  const dialog = screen.getByRole('dialog', { name: 'Environment' });
  fireEvent.click(within(dialog).getByRole('radio', { name: 'No environment' }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }));
  expect(screen.queryByText('Development is no longer available to you.')).toBeNull();
  await waitFor(() => expect(run()).toBeEnabled());
  fireEvent.click(run());
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith('/new-job'));
  const [sent] = vi.mocked(createAgentJob).mock.calls[1];
  expect(sent).toMatchObject({ environment_id: null, attachment_ids: [41] });
});

it('keeps the chosen environment when it cannot be read again after a refusal', async () => {
  const standard = environments[0];
  const other = { ...standard, id: 'env-other', name: 'Staging', is_default: false };
  environments = [standard, other];
  await open(['owner/repository']);
  fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: /Environment/ }));
  const dialog = screen.getByRole('dialog', { name: 'Environment' });
  fireEvent.click(within(dialog).getByRole('radio', { name: /^Staging/ }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }));

  environments = [standard];
  vi.mocked(listEnvironments).mockRejectedValueOnce(new APIError('HTTP_ERROR', 'Bad gateway', 502));
  fireEvent.click(run());
  expect(await screen.findByText(/Bad gateway/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  expectMessageKept();
  await waitFor(() => expect(run()).toBeEnabled());

  // Never the repository's default in its place.
  fireEvent.click(run());
  expect(await screen.findByText('Staging is no longer available to you.')).toBeInTheDocument();
  expect(vi.mocked(createAgentJob).mock.calls.map(([sent]) => sent.environment_id)).toEqual([
    'env-other',
    'env-other',
  ]);
  expect(run()).toBeDisabled();
});
