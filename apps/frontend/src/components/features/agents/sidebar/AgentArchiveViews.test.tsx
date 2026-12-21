// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJob } from '../types';

const mocks = vi.hoisted(() => ({
  archive: vi.fn(),
  restore: vi.fn(),
  reload: vi.fn(),
  reloadProjects: vi.fn(),
  replace: vi.fn(),
  useConversationList: vi.fn(),
  useAgentProjects: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  usePathname: () => '/job-1',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: mocks.replace }),
}));

// `prefetch` is for Next, not the DOM: React warns about a boolean on `<a>`.
vi.mock('next/link', () => ({
  default: ({
    href,
    prefetch,
    children,
    ...props
  }: React.ComponentProps<'a'> & { prefetch?: boolean | null }) => (
    <a href={typeof href === 'string' ? href : ''} data-prefetch={String(prefetch)} {...props}>
      {children}
    </a>
  ),
}));

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({ state: { user: { user_name: 'Test User', email: 'test@example.com' } } }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});

vi.mock('@/lib/api/agents', () => ({
  listAgentConversations: vi.fn(),
  archiveAgentJob: mocks.archive,
  restoreAgentJob: mocks.restore,
  getAgentJob: vi.fn().mockRejectedValue(new Error('fixture')),
  getAgentJobThread: vi.fn().mockRejectedValue(new Error('fixture')),
}));

vi.mock('./useConversationList', () => ({ useConversationList: mocks.useConversationList }));

vi.mock('../useAgentProjects', () => ({
  useAgentProjects: mocks.useAgentProjects,
}));

import { AboutProvider } from '@/components/AboutDialog';
import { AgentsSidebar } from './AgentsSidebar';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { soleTurnConversationState } from '@/test/conversationState';
import { chooseRowAction } from '@/test/sidebarRows';

function job(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'job-1',
    threadId: 'thread-1',
    turnNo: 1,
    createdAt: new Date().toISOString(),
    title: 'Development environment setup',
    state: 'done',
    conversationState: soleTurnConversationState(overrides.state ?? 'done'),
    repo: 'owner/repo',
    baseSha: 'abcdef1',
    branch: 'agent/thread-1',
    runtime: 'claude-code',
    model: 'model',
    sandbox: '',
    attempts: [],
    events: [],
    diffFiles: [],
    gates: [],
    ...overrides,
  };
}

beforeEach(() => {
  mocks.useConversationList.mockReturnValue({
    rows: [
      { key: 'thread-1', job: job(), jobIds: ['job-1'], archived: false, lastActivityAt: null },
    ],
    cursor: null,
    loading: false,
    error: null,
    reload: mocks.reload,
    loadMore: vi.fn(),
  });
  mocks.useAgentProjects.mockReturnValue({
    projects: [{ repo: 'owner/repo', task_count: 1, active_count: 0, last_activity_at: null }],
    loading: false,
    error: null,
    reload: mocks.reloadProjects,
  });
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('agent task archiving', () => {
  it('archives a conversation from its sidebar row, leaves an active task, and shows the hidden row again once it is unarchived elsewhere', async () => {
    mocks.archive.mockResolvedValue({
      thread_id: 'thread-1',
      archived: true,
      archived_at: new Date().toISOString(),
    });

    // The agents layout holds About for the sidebar's account row.
    render(
      <AboutProvider>
        <AgentsSidebar />
      </AboutProvider>,
    );
    expect(mocks.useConversationList).toHaveBeenCalledWith(expect.objectContaining({ refresh: 0 }));
    mocks.useConversationList.mockClear();
    chooseRowAction('Development environment setup', 'Archive task');

    await waitFor(() => expect(mocks.archive).toHaveBeenCalledWith('job-1'));
    expect(mocks.reloadProjects).toHaveBeenCalledOnce();
    expect(mocks.useConversationList).toHaveBeenCalledWith(expect.objectContaining({ refresh: 1 }));
    expect(mocks.replace).toHaveBeenCalledWith('/');
    expect(screen.queryByText('Development environment setup')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Archived' })).toHaveAttribute('href', '/archived');

    // Unarchived elsewhere: the locally hidden row comes back.
    act(() => announceAgentSessionsChanged({ threadIds: ['thread-1'], archived: false }));
    expect(await screen.findByText('Development environment setup')).toBeInTheDocument();
  });
});
