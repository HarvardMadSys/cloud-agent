// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentConfig, listRepoBranches } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { getInsights } from '@/lib/api/insights';
import { listMcpConnections } from '@/lib/api/mcp';
import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { getUserProfile } from '@/lib/api/userProfile';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { agentConfig } from '@/test/connectionConfig';

import { TaskComposer } from './TaskComposer';

// The new-task composer for a reader of Chinese: its own words, not English
// left beside the translated ones.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/',
}));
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
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.mocked(getInsights).mockRejectedValue(new Error('unavailable'));
  vi.mocked(getUserProfile).mockRejectedValue(new Error('unavailable'));
  vi.mocked(listSkills).mockResolvedValue([]);
  vi.mocked(listMcpConnections).mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(listSshServers).mockResolvedValue({ servers: [] } as never);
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
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({ repos: ['owner/repository'], github_connected: true }),
  );
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

function view(initialRepo?: string) {
  return render(
    <LocaleProvider>
      <TaskComposer initialRepo={initialRepo} />
    </LocaleProvider>,
  );
}

it('says in Chinese that skills did not load, and offers to load them again', async () => {
  vi.mocked(listSkills)
    .mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: ', 502))
    .mockResolvedValue([]);
  view();
  const notice = await screen.findByText(/^无法加载你的 Skills。/);
  expect(notice).toHaveTextContent('无法加载你的 Skills。你仍可以使用账户默认设置开始任务。');
  expect(notice.textContent!.replace(/Skills/g, '')).not.toMatch(/[A-Za-z]/);
  fireEvent.click(screen.getByRole('button', { name: '重新加载 Skills' }));
  await waitFor(() => expect(screen.queryByText(/^无法加载你的 Skills。/)).toBeNull());
});

it.each([
  [true, 1],
  [false, 0],
])('says under the branches whether some are left out (%s)', async (truncated, notes) => {
  vi.mocked(listRepoBranches).mockResolvedValue({ default: 'dev', branches: ['dev'], truncated });
  view('owner/repository');
  fireEvent.click(await screen.findByRole('button', { name: '分支' }));
  await screen.findByRole('option', { name: 'dev' });
  expect(screen.queryAllByText('这个仓库的分支没有全部列在这里。')).toHaveLength(notes);
});
