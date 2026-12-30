// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DeferredAdminSidebar } from '@/components/features/admin/DeferredAdminSidebar';
import { AgentsSidebar } from './AgentsSidebar';

const api = vi.hoisted(() => ({ list: vi.fn(), projects: vi.fn() }));
// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/admin/usage',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), prefetch: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
    translate('en', key, vars);
  return {
    useAuth: () => ({ state: { user: { id: 'alice' } } }),
    useT: () => t,
    useLocale: () => ({ locale: 'en', t }),
  };
});
vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
}));
// Read receipts belong to the account, not to the task list, and are still read.
vi.mock('@/lib/api/agents/readReceipts', () => {
  const none = vi.fn(async () => ({ user_id: 'alice', receipts: [], next_cursor: null }));
  return { listAgentReadReceipts: none, saveAgentReadReceipts: none };
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('AgentsSidebar on an admin page', () => {
  it('shows the admin sections in place of the tasks, without loading or polling task lists', async () => {
    // An admin page brings the sections with it.
    await DeferredAdminSidebar.load();
    vi.useFakeTimers();
    await act(async () => render(<AgentsSidebar adminNavigation={{ backHref: '/a' }} />));
    const sections = screen.getByRole('navigation', { name: 'Admin sections' });
    expect(within(sections).getAllByRole('link')).toHaveLength(13);
    expect(within(sections).getByRole('link', { name: 'Usage' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute('href', '/a');
    expect(screen.getByRole('button', { name: 'Search' })).toHaveTextContent('Ctrl K');
    expect(screen.queryByRole('navigation', { name: 'Settings' })).not.toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(api.list).not.toHaveBeenCalled();
    expect(api.projects).not.toHaveBeenCalled();
  });
});
