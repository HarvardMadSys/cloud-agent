// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// The admin layout is the one access check: the pages under it read cross-user data without
// asking again. These are the pages that used to ask, each served as the router serves it.

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ComponentType } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AuthProvider, useAuth } from '@/components/providers/AuthProvider';
import { getSessionUser, type AgentAccessApi } from '@/lib/api/session';

import SessionPage from './conversations/[threadId]/page';
import ActivityPage from './conversations/page';
import ServersPage from './hosts/page';
import AdminLayout from './layout';
import TurnPage from './runs/[jobId]/page';
import SandboxPage from './sandboxes/[sandboxId]/page';
import SandboxesPage from './sandboxes/page';
import GitHubAppPage from './settings/github-app/page';

// Tested in `adminPreload.test.tsx`; here it would read once the test is over.
vi.mock('./usePreloadedAdminPages', () => ({ usePreloadedAdminPages: vi.fn() }));
vi.mock('@/lib/api/session', () => ({ getSessionUser: vi.fn(), endSession: vi.fn() }));
vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ sandboxId: 'sbx_1', threadId: 'thread_1', jobId: 'job_1' }),
}));

const ADMIN: AgentAccessApi = { allowed: true, permissions: ['agent.use', 'agent.admin'] };

/** Each page, and a text it shows an administrator before any read has answered. */
const PAGES: [string, ComponentType, string | RegExp][] = [
  ['Activity', ActivityPage, 'Explore sandboxes, sessions, and turns across users.'],
  ['a session', SessionPage, 'Inspect session activity, agent turns, and resource usage.'],
  ['Servers', ServersPage, 'Manage compute resources, server capacity, and sandbox placement.'],
  ['a turn', TurnPage, /^Inspect execution results/],
  ['Sandboxes', SandboxesPage, /^Inspect retained environments/],
  ['a sandbox', SandboxPage, 'Refresh trajectory'],
  ['GitHub App setup', GitHubAppPage, /^Let users connect GitHub/],
];

const read = vi.fn(() => new Promise<Response>(() => {}));

function RefreshAccess() {
  const { refreshUser } = useAuth();
  return <button onClick={() => void refreshUser()}>Refresh access</button>;
}

function serve(Page: ComponentType) {
  render(
    <AuthProvider>
      <RefreshAccess />
      <AdminLayout>
        <Page />
      </AdminLayout>
    </AuthProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  read.mockImplementation(() => new Promise<Response>(() => {}));
  vi.stubGlobal('fetch', read);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('an admin page under the admin layout', () => {
  const refused: (AgentAccessApi | undefined)[] = [
    undefined,
    { allowed: false, permissions: ['agent.use', 'agent.admin'] },
    { allowed: true, permissions: ['agent.use'] },
  ];

  it.each(PAGES.flatMap(([name, Page]) => refused.map((access) => [name, Page, access] as const)))(
    'refuses %s without reading anything for %j',
    async (_name, Page, access) => {
      vi.mocked(getSessionUser).mockResolvedValue({ id: 'user-1', agent_access: access });
      serve(Page);
      expect(await screen.findByRole('heading', { name: 'Admin access required' })).toBeVisible();
      expect(read).not.toHaveBeenCalled();
    },
  );

  it.each(PAGES)(
    'removes %s once access is withdrawn, and opens it anew once it returns',
    async (_name, Page, text) => {
      vi.mocked(getSessionUser).mockResolvedValue({ id: 'user-1', agent_access: ADMIN });
      serve(Page);
      expect(await screen.findByText(text)).toBeInTheDocument();
      vi.mocked(getSessionUser).mockResolvedValue({
        id: 'user-1',
        agent_access: { allowed: true, permissions: ['agent.use'] },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Refresh access' }));
      expect(await screen.findByRole('heading', { name: 'Admin access required' })).toBeVisible();
      expect(screen.queryByText(text)).not.toBeInTheDocument();
      vi.mocked(getSessionUser).mockResolvedValue({ id: 'user-1', agent_access: ADMIN });
      fireEvent.click(screen.getByRole('button', { name: 'Refresh access' }));
      expect(await screen.findByText(text)).toBeInTheDocument();
    },
  );
});
