// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Which skills a run names after the Skills dialog was open while the account's list changed or
// could not be read. It names none where the reader chose none: the server then takes the defaults.

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { createAgentJob, getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills, type SkillSummaryApi } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import '@/test/composerParts';
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { deferred } from '@/test/deferred';
import { environmentList, globalEnvironment } from '@/test/environments';
import { loadPopupParts } from '@/test/popupParts';
import { skillSummary } from '@/test/skills';
import { TaskComposer } from './TaskComposer';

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
vi.mock('@/lib/api/mcp', () => ({ listMcpConnections: vi.fn() }));
vi.mock('@/lib/api/sshServers', () => ({ listSshServers: vi.fn() }));

const alpha = (default_enabled: boolean) => skillSummary({ id: 1, name: 'Alpha', default_enabled });
const beta = (default_enabled: boolean) => skillSummary({ id: 2, name: 'Beta', default_enabled });
const gamma = skillSummary({ id: 3, name: 'Gamma' });
const away = new Error('The service is away.');

beforeAll(loadPopupParts);
beforeEach(() => {
  localStorage.clear();
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ configured: true, servers: [] });
  vi.mocked(listEnvironments).mockResolvedValue(environmentList(globalEnvironment()));
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globalEnvironment());
  vi.mocked(createAgentJob).mockResolvedValue({ id: 'ajob_1' } as never);
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: ['owner/a'],
      runtimes: ['claude-code'],
      ...offering(['model-a']),
      default_model: 'model-a',
      default_model_connection_id: TEST_CONNECTION,
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(listRepoBranches).mockResolvedValue({
    default: 'main',
    branches: ['main'],
    truncated: false,
  });
});
afterEach(() => {
  cleanup();
  clearAccountResources();
  vi.resetAllMocks();
});

async function openNewTask() {
  const page = render(<TaskComposer initialRepo="owner/a" />);
  const box = await screen.findByRole('textbox', { name: 'What shall we build?' });
  fireEvent.change(box, { target: { value: 'Review the diff' } });
  return page;
}

async function openSkills() {
  fireEvent.click(screen.getByRole('button', { name: 'Add to message' }));
  fireEvent.click(await screen.findByRole('menuitem', { name: /Skills/ }));
  await screen.findByRole('dialog', { name: 'Skills' });
}

const toggle = (name: string) => screen.findByRole('switch', { name });

/** The skills named by the request, or undefined where it names none. */
async function applyAndRun() {
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  const run = screen.getByRole('button', { name: 'Run' });
  await waitFor(() => expect(run).toBeEnabled());
  fireEvent.click(run);
  await waitFor(() => expect(createAgentJob).toHaveBeenCalledOnce());
  return vi.mocked(createAgentJob).mock.calls[0][0].skill_ids;
}

it('names none after a first read that failed was tried again in the dialog', async () => {
  vi.mocked(listSkills).mockRejectedValue(away);
  await openNewTask();
  await screen.findByText(/You can still start a task with your account defaults/);
  await openSkills();
  const retry = await screen.findByRole('button', { name: 'Retry' });
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  vi.mocked(listSkills).mockResolvedValue([alpha(true)]);
  fireEvent.click(retry);
  expect(await toggle('Alpha')).toBeChecked();
  expect(await applyAndRun()).toBeUndefined();
});

it('names none when the dialog was open before the first list came', async () => {
  const first = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValue(first.promise);
  await openNewTask();
  await openSkills();
  await act(async () => first.resolve([alpha(true), gamma]));
  expect(await toggle('Alpha')).toBeChecked();
  expect(await toggle('Gamma')).not.toBeChecked();
  expect(await applyAndRun()).toBeUndefined();
});

it.each([
  ['on', [alpha(true), beta(true)], ['Alpha', 'Beta']],
  ['off', [alpha(false), beta(false)], []],
])('names none when a default was turned %s elsewhere', async (_name, skills, on) => {
  vi.mocked(listSkills).mockResolvedValue([alpha(true), beta(false)]);
  await openNewTask();
  await waitFor(() => expect(listSkills).toHaveBeenCalledOnce());
  await act(async () => undefined);
  const now = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValue(now.promise);
  await openSkills();
  expect(await toggle('Alpha')).toBeChecked();
  await act(async () => now.resolve(skills));
  const checked = () => screen.queryAllByRole('switch', { checked: true });
  await waitFor(() => expect(checked().map(({ title }) => title)).toEqual(on));
  expect(await applyAndRun()).toBeUndefined();
});

it('names the defaults of now with a skill that was switched on over the last list', async () => {
  vi.mocked(listSkills).mockResolvedValue([alpha(true), beta(false), gamma]);
  await openNewTask();
  await waitFor(() => expect(listSkills).toHaveBeenCalledOnce());
  await act(async () => undefined);
  const now = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValue(now.promise);
  await openSkills();
  fireEvent.click(await toggle('Gamma'));
  await act(async () => now.resolve([alpha(true), beta(true), gamma]));
  expect(await applyAndRun()).toEqual([1, 2, 3]);
});

it('offers no skill on a later visit until the defaults are known, then adds to them', async () => {
  vi.mocked(listSkills).mockResolvedValue([alpha(true), beta(false)]);
  const first = await openNewTask();
  await waitFor(() => expect(listSkills).toHaveBeenCalledOnce());
  await act(async () => undefined);
  first.unmount();

  vi.mocked(listSkills).mockRejectedValue(away);
  await openNewTask();
  await screen.findByText(/You can still start a task with your account defaults/);
  const again = deferred<SkillSummaryApi[]>();
  vi.mocked(listSkills).mockReturnValue(again.promise);
  await openSkills();
  expect(screen.queryByRole('switch')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled();
  await act(async () => again.resolve([alpha(true), beta(false)]));
  expect(await toggle('Alpha')).toBeChecked();
  fireEvent.click(await toggle('Beta'));
  expect(await applyAndRun()).toEqual([1, 2]);
});
