// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Every text in the admin console says which language it is in. The console
// is in the administrator's language: a page that follows it (People here) is
// marked in it, and the pages and pieces that are English only are marked
// English, whichever language is chosen. A screen reader reads each in its own
// voice, and the browser offers to translate only what is not in the reader's.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ComponentType, ReactNode } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider } from '@/components/providers/AuthProvider';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { listAccounts } from '@/lib/api/accounts';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import { listAdminTeams } from '@/lib/api/adminTeams';
import { getSessionUser, type AgentAccessApi } from '@/lib/api/session';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import ActivityPage from './activity/page';
import AuditPage from './audit/page';
import SessionPage from './conversations/[threadId]/page';
import DatabasePage from './database/page';
import ServersPage from './hosts/page';
import AdminLayout from './layout';
import MeasurementsPage from './measurements/page';
import OverviewPage from './page';
import TurnPage from './runs/[jobId]/page';
import SandboxPage from './sandboxes/[sandboxId]/page';
import SandboxesPage from './sandboxes/page';
import GitHubAppPage from './settings/github-app/page';
import SettingsPage from './settings/page';
import UsagePage from './usage/page';
import PeoplePage from './users/page';
import TeamPage from './users/teams/[teamId]/page';
import AdminTeamsPage from './users/teams/page';

vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('@/lib/api/accounts', () => ({ listAccounts: vi.fn(), updateAccount: vi.fn() }));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: vi.fn() }));
vi.mock('@/lib/api/adminTeams', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminTeams')>()),
  listAdminTeams: vi.fn(),
}));
// Pages read their filters from the address bar, and what they show from their path.
vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(window.location.search),
  useParams: () => ({ sandboxId: 'sbx_1', threadId: 'thread_1', jobId: 'job_1', teamId: 'team_1' }),
}));

const ADMIN: AgentAccessApi = { allowed: true, permissions: ['agent.use', 'agent.admin'] };

beforeAll(async () => {
  // Chinese loads on demand; choosing it then switches the page at once.
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  // The language chosen in one test is remembered; each starts in English.
  window.localStorage.clear();
  window.history.replaceState(null, '', '/admin/users');
  vi.mocked(listAccounts).mockResolvedValue({ accounts: [], total: 0 });
  vi.mocked(listAdminTeams).mockResolvedValue({ teams: [], next_before: null });
  vi.mocked(getAgentAdminSettings).mockResolvedValue({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: true, groups: [], bootstrap_missing: [] },
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** The language `element`'s text is marked as being in. */
function langOf(element: Element): string | null | undefined {
  return element.closest('[lang]')?.getAttribute('lang');
}

/** `page` in the admin console, for an account with `access`, in Chinese. */
function inChinese(page: ReactNode, access: AgentAccessApi = ADMIN) {
  vi.mocked(getSessionUser).mockResolvedValue({ id: 'admin-1', agent_access: access });
  render(
    <LocaleProvider>
      <AuthProvider>
        <LanguageMenu />
        <AdminLayout>{page}</AdminLayout>
      </AuthProvider>
    </LocaleProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
}

describe("the admin console's language", () => {
  it("marks a page that follows the administrator's language in it", async () => {
    inChinese(<PeoplePage />);
    expect(langOf(await screen.findByText('此视图中没有账号。'))).toBe('zh-Hans');
    expect(langOf(screen.getByText('用户'))).toBe('zh-Hans');
    expect(langOf(screen.getByRole('navigation', { name: '用户视图' }))).toBe('zh-Hans');
  });

  it('marks the English-only pieces of such a page English', async () => {
    inChinese(<PeoplePage />);
    expect(langOf(await screen.findByRole('heading', { level: 1, name: 'Admin' }))).toBe('en');
    expect(langOf(screen.getByRole('link', { name: 'Servers' }))).toBe('en');
    expect(langOf(await screen.findByText(/^Administrator setup required/))).toBe('en');
  });

  it("marks an English-only page English, and its tabs in the administrator's language", async () => {
    inChinese(<AdminTeamsPage />);
    expect(langOf(await screen.findByText('No active teams.'))).toBe('en');
    expect(langOf(screen.getByText(/^Every team on the platform/))).toBe('en');
    expect(langOf(screen.getByRole('link', { name: '团队' }))).toBe('zh-Hans');
  });

  // Each English-only page, while it reads the server (which never answers here).
  it.each<[string, ComponentType, string | RegExp]>([
    ['Overview', OverviewPage, /^Applications waiting, failed turns/],
    ['Servers', ServersPage, 'Manage compute resources, server capacity, and sandbox placement.'],
    ['Sandboxes', SandboxesPage, /^Inspect retained environments/],
    ['a sandbox', SandboxPage, 'Refresh trajectory'],
    ['Activity', ActivityPage, 'Explore sandboxes, sessions, and turns across users.'],
    ['a session', SessionPage, 'Inspect session activity, agent turns, and resource usage.'],
    ['a turn', TurnPage, /^Inspect execution results/],
    ['Usage', UsagePage, /^Review the token usage agents reported/],
    ['Measurements', MeasurementsPage, /^Explore operation timings/],
    ['Database', DatabasePage, /^Inspect stored records/],
    ['Audit log', AuditPage, 'Who did what, to whom, and what came of it.'],
    ['Settings', SettingsPage, /^Configure the workspace/],
    ['GitHub App setup', GitHubAppPage, /^Let users connect GitHub/],
    ['Teams', AdminTeamsPage, /^Every team on the platform/],
    ['a team', TeamPage, 'Admin · Users · Teams'],
  ])('marks %s English', async (_name, Page, text) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => {})),
    );
    inChinese(<Page />);
    expect(langOf(await screen.findByText(text))).toBe('en');
  });

  it('marks the notice an account without admin access sees English', async () => {
    inChinese(<PeoplePage />, { allowed: true, permissions: ['agent.use'] });
    expect(langOf(await screen.findByRole('heading', { name: 'Admin access required' }))).toBe(
      'en',
    );
  });
});
