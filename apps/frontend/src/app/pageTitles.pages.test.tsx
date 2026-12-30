// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// `pageTitles.test.ts` checks every page.

import { cleanup, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJob } from '@/components/features/agents/types';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';

const chat = vi.hoisted(() => ({ job: null as AgentJob | null, loading: false }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/job-a',
  useRouter: () => ({ prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/components/providers', async (original) => ({
  ...(await original<typeof import('@/components/providers')>()),
  useAuth: () => ({ state: { user: null, loading: false } }),
}));
vi.mock('@/components/features/agents/reading/useAgentJob', () => ({
  useAgentJob: () => ({ ...chat, error: null, events: [], reload: vi.fn() }),
}));
vi.mock('@/components/features/agents/job-detail/JobDetail', () => ({ JobDetail: () => null }));
vi.mock('@/components/features/agents/composer/TaskComposer', () => ({
  TaskComposer: () => null,
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(() => new Promise(() => {})),
}));
vi.mock('@/lib/api/accounts', () => ({
  getAuthOptions: vi.fn(() => new Promise(() => {})),
  listBrowserAccounts: vi.fn(() => new Promise(() => {})),
}));

import { AdminNavigation } from './(agents)/admin/AdminNavigation';
import AgentJobPage from './(agents)/[jobId]/page';
import AgentsPage from './(agents)/page';
import KeyboardShortcutsPage from './(agents)/settings/keyboard-shortcuts/page';
import RootError from './error';
import NotFound from './not-found';
import LoginPageClient from '@/components/features/auth/LoginPageClient';

const site = {
  ...NEUTRAL_SITE_CONFIG,
  branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Example Agents' },
};
const inSite = (page: ReactNode) => <SiteConfigProvider config={site}>{page}</SiteConfigProvider>;

afterEach(() => {
  cleanup();
  chat.job = null;
  chat.loading = false;
});

describe('page titles', () => {
  it('name the home page after the new task it starts', async () => {
    render(inSite(await AgentsPage({})));
    expect(document.title).toBe('New task · Example Agents');
  });

  it('name a chat after its title, and generically while it loads', () => {
    chat.loading = true;
    const view = render(inSite(<AgentJobPage />));
    expect(document.title).toBe('Task · Example Agents');

    chat.loading = false;
    chat.job = { id: 'job-a', threadId: 'thread-a', title: 'Fix the flaky build' } as AgentJob;
    view.rerender(inSite(<AgentJobPage />));
    expect(document.title).toBe('Fix the flaky build · Example Agents');
  });

  it('name a settings section after its heading', () => {
    render(inSite(<KeyboardShortcutsPage />));
    expect(document.title).toBe('Keyboard shortcuts · Example Agents');
  });

  it('name an admin page after the section it belongs to', () => {
    render(inSite(<AdminNavigation current="runs" />));
    expect(document.title).toBe('Activity · Admin · Example Agents');
  });

  it('name the sign-in page', () => {
    render(inSite(<LoginPageClient initialConfig={{ signup_enabled: true }} />));
    expect(document.title).toBe('Sign in · Example Agents');
  });

  it('name the pages for an address that is not one, and for a page that failed', async () => {
    const view = render(inSite(<NotFound />));
    await screen.findByRole('heading', { name: 'Page not found' });
    expect(document.title).toBe('Page not found · Example Agents');

    view.rerender(inSite(<RootError error={new Error('boom')} reset={() => {}} />));
    expect(document.title).toBe('This page could not be displayed · Example Agents');
  });
});
