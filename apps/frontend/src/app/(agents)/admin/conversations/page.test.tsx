// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Setup notices have their own tests; this page uses a configured deployment.
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  AdminConversationDetail,
  AdminConversationMatch,
  AdminConversationsPage,
} from '@/lib/api/adminConversations';
import { getAdminConversation, getAdminConversations } from '@/lib/api/adminConversations';
import { getAdminRuns } from '@/lib/api/adminRuns';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { APIError } from '@/lib/utils/errors';
import { inTimeZone } from '@/test/timeZone';

const context = vi.hoisted(() => ({ user: 'admin', query: '', threadId: 'thread-1' }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        id: context.user,
        agent_access: {
          allowed: true,
          permissions: ['agent.use', 'agent.admin'],
        },
      },
    },
  }),
}));
// The user filter names the applied user through the account search.
vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(async () => ({ accounts: [], total: 0 })),
}));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(context.query),
  useParams: () => ({ threadId: context.threadId }),
}));
vi.mock('@/lib/api/adminConversations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConversations')>()),
  getAdminConversations: vi.fn(),
  getAdminConversation: vi.fn(),
}));
vi.mock('@/lib/api/adminRuns', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminRuns')>()),
  getAdminRuns: vi.fn(),
}));

import { openAbout } from '../aboutTestFixtures';
import Detail from './[threadId]/page';
import SessionDetail from '../sessions/[threadId]/page';
import { deferred } from '@/test/deferred';

const since = '2026-09-10T08:00:00Z';
const until = '2026-09-17T08:00:00Z';
function conversation(overrides: Partial<AdminConversationMatch> = {}): AdminConversationMatch {
  return {
    thread_id: 'thread-1',
    title: 'Fix login',
    user_id: 'owner',
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
    created_at: since,
    last_activity_at: until,
    archived_at: null,
    deleted_at: null,
    state: 'idle',
    turn_count: 3,
    latest_job_id: 'job-3',
    latest_turn_no: 3,
    latest_turn_state: 'succeeded',
    latest_runtime: 'claude-code',
    latest_model: 'model-b',
    last_matching_turn_at: since,
    ...overrides,
  };
}
function page(rows = [conversation()], next: string | null = null): AdminConversationsPage {
  return { conversations: rows, since, until, next_cursor: next };
}
function detail(): AdminConversationDetail {
  return {
    conversation: conversation(),
    next_cursor: null,
    turns: [3, 2, 1].map((number) => ({
      id: `job-${number}`,
      thread_id: 'thread-1',
      title: 'Fix login',
      turn_no: number,
      user_id: 'owner',
      repo: 'org/repo',
      project_name: null,
      project_repositories: [],
      runtime: 'claude-code',
      model: number === 3 ? 'model-b' : 'model-a',
      reasoning_effort: null,
      execution_profile: 'trusted-v1',
      state: 'succeeded',
      created_at: since,
      updated_at: until,
      hosts: [],
      physical_hosts: [],
      tool_calls: number,
      resource_summary: null,
      matches_filters: number !== 3,
      fork_source_job_id: null,
    })),
  };
}
beforeEach(() => {
  vi.clearAllMocks();
  Object.assign(context, { user: 'admin', query: '', threadId: 'thread-1' });
  vi.mocked(getAdminConversations).mockResolvedValue(page());
  vi.mocked(getAdminConversation).mockResolvedValue(detail());
  vi.mocked(getAdminRuns).mockResolvedValue({ runs: [], next_cursor: null, since, until });
});
afterEach(cleanup);

describe('a task whose newest turn waits', () => {
  const wait: NonNullable<AdminConversationDetail['wait']> = {
    cause: 'server_offline',
    said_of: 'only',
    host: 'runner-a',
    physical_host: 'oak',
    sandbox_id: null,
    slots_used: null,
    slots: null,
    earlier: null,
    running_turns: null,
    turn_limit: null,
    own_limit: null,
    retry_at: null,
    reason: null,
  };
  const line = () => screen.queryByRole('group', { name: 'Why it waits' });

  it('says which turn waits and why, and still does with older turns below', async () => {
    const { turns } = detail();
    vi.mocked(getAdminConversation)
      .mockResolvedValueOnce({ ...detail(), turns: turns.slice(0, 1), next_cursor: 'older', wait })
      .mockResolvedValueOnce({ ...detail(), turns: turns.slice(1), wait: null });
    render(<Detail />);
    await screen.findByText('Turn 3', { selector: 'p a' });
    const words = 'Turn 3 waits. Only oak can run this turn, and it is offline.';
    expect(line()).toHaveTextContent(words);
    expect(
      within(line()!)
        .getAllByRole('link')
        .map((link) => link.getAttribute('href')),
    ).toEqual(['/admin/runs/job-3', '/admin/servers/runner-a']);

    fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
    await screen.findByRole('link', { name: 'Turn 1' });
    expect(line()).toHaveTextContent(words);
  });

  it.each([null, undefined, { ...wait, cause: 'unknown' as const }])(
    'says nothing for %o',
    async (none) => {
      vi.mocked(getAdminConversation).mockResolvedValue({ ...detail(), wait: none });
      render(<Detail />);
      await screen.findByRole('link', { name: 'Turn 3' });
      expect(line()).not.toBeInTheDocument();
    },
  );
});

describe('the head of a task', () => {
  it('heads a task with its title and its ID once, which a button copies', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    render(<Detail />);
    // Until the session is read, the page is named for what it is.
    expect(screen.getByRole('heading', { level: 1, name: 'Task' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { level: 1, name: 'Fix login' })).toBeInTheDocument();
    expect(screen.getAllByText('thread-1')).toHaveLength(1);
    expect(screen.queryByText(/titles taken from the owner/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Copy task ID' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('thread-1'));
    expect(await screen.findByText('task ID copied')).toHaveAttribute('role', 'status');
    vi.unstubAllGlobals();
  });

  it('names a task whose title came from its prompt by its repository, not its ID twice', async () => {
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: conversation({ title: null }),
    });
    render(<Detail />);
    expect(await screen.findByRole('heading', { name: 'Task in org/repo' })).toBeInTheDocument();
    expect(screen.getAllByText('thread-1')).toHaveLength(1);
    expect(
      within(openAbout('Task in org/repo')).getByText(/titles taken from the owner/),
    ).toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: conversation({ title: null, repo: null }),
    });
    render(<SessionDetail />);
    expect(await screen.findByRole('heading', { name: 'Scratch task' })).toBeInTheDocument();
  });

  it('names a task without a repository Scratch, as its owner sees it', async () => {
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: conversation({ repo: null }),
    });
    render(<Detail />);
    await screen.findByRole('heading', { name: 'Fix login' });
    expect(screen.getByText('None (Scratch)')).toBeInTheDocument();
  });

  it("names a project's task after the project, with its repositories", async () => {
    const project = conversation({
      repo: null,
      project_name: 'Checkout',
      project_repositories: ['org/api', 'org/web'],
    });
    vi.mocked(getAdminConversation).mockResolvedValue({ ...detail(), conversation: project });
    render(<Detail />);
    expect(await screen.findByText('Project Checkout: org/api, org/web')).toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: { ...project, title: null },
    });
    render(<Detail />);
    expect(await screen.findByRole('heading', { name: 'Task in Checkout' })).toBeInTheDocument();
  });
});

describe('the turns of a task', () => {
  it('links the task’s user to their account page', async () => {
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: 'owner', email: 'owner@example.edu' } as AccountEntry],
    });
    render(<Detail />);
    const label = await screen.findByText('User', { selector: 'dt' });
    expect(
      await within(label.parentElement!).findByRole('link', { name: 'owner@example.edu' }),
    ).toHaveAttribute('href', '/admin/users/owner');
  });

  it('keeps all turns in order, marks matches and carries selection to execution details', async () => {
    context.query = new URLSearchParams({ since, until, model: 'model-a' }).toString();
    render(<Detail />);
    await screen.findByRole('heading', { name: 'Fix login' });
    expect(screen.getAllByRole('link', { name: /^Turn / }).map((link) => link.textContent)).toEqual(
      ['Turn 3', 'Turn 2', 'Turn 1'],
    );
    expect(screen.getAllByText('Matches filters')).toHaveLength(2);
    expect(screen.getByText('Outside filters')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Turn 3' })).toHaveAttribute(
      'href',
      `/admin/runs/job-3?${context.query}`,
    );
    expect(screen.getByRole('link', { name: 'Tasks' })).toHaveAttribute(
      'href',
      `/admin/activity?${context.query}`,
    );
  });

  describe('in New York', () => {
    inTimeZone('America/New_York');

    it("prints the task's times in local time and in UTC, with no hover needed", async () => {
      render(<Detail />);
      await screen.findByRole('heading', { name: 'Fix login' });
      const value = (label: string) =>
        screen.getByText(label, { selector: 'dt' }).nextElementSibling;
      expect(value('Created')).toHaveTextContent('Sep 10, 2026, 4:00:00 AM EDT');
      expect(value('Created')).toHaveTextContent('Sep 10, 2026, 8:00:00 AM UTC');
      expect(value('Last active')).toHaveTextContent('Sep 17, 2026, 4:00:00 AM EDT');
      expect(value('Last active')).toHaveTextContent('Sep 17, 2026, 8:00:00 AM UTC');
    });
  });

  it('opens a task at its /admin/sessions address with the entire history, not the list default window', async () => {
    render(<SessionDetail />);
    await screen.findByRole('heading', { name: 'Fix login' });
    await screen.findByRole('link', { name: 'Turn 1' });
    expect(screen.getByRole('link', { name: 'Tasks' })).toHaveAttribute('href', '/admin/activity');
    expect(getAdminConversation).toHaveBeenCalledWith('thread-1', {}, expect.any(AbortSignal));
    expect(screen.queryByText('Matches filters')).not.toBeInTheDocument();
  });

  it('loads older turns without replacing newer ones and identifies inherited executions', async () => {
    const all = detail();
    const inherited = { ...all.turns[2], fork_source_job_id: 'original-job' };
    vi.mocked(getAdminConversation)
      .mockResolvedValueOnce({ ...all, turns: [all.turns[0]], next_cursor: 'older' })
      .mockResolvedValueOnce({ ...all, turns: [all.turns[1], inherited] });
    render(<Detail />);
    await screen.findByRole('link', { name: 'Turn 3' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
    await screen.findByRole('link', { name: 'Turn 1' });
    expect(screen.getAllByRole('link', { name: /^Turn / })).toHaveLength(3);
    expect(screen.getByRole('link', { name: 'Ran in the original task' })).toHaveAttribute(
      'href',
      '/admin/runs/original-job',
    );
    expect(getAdminConversation).toHaveBeenLastCalledWith(
      'thread-1',
      { cursor: 'older' },
      expect.any(AbortSignal),
    );
  });

  it('clears the previous task and aborts older-turn reads when navigating', async () => {
    const pending = deferred<AdminConversationDetail>();
    vi.mocked(getAdminConversation)
      .mockResolvedValueOnce({ ...detail(), next_cursor: 'older' })
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce({
        ...detail(),
        conversation: conversation({ thread_id: 'thread-2', title: 'New chat' }),
        turns: [],
      });
    const view = render(<Detail />);
    await screen.findByRole('link', { name: 'Turn 3' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
    context.threadId = 'thread-2';
    view.rerender(<Detail />);
    await screen.findByRole('heading', { name: 'New chat' });
    expect(vi.mocked(getAdminConversation).mock.calls[1][2]?.aborted).toBe(true);
    await act(async () => pending.resolve(detail()));
    expect(screen.queryByRole('link', { name: 'Turn 3' })).not.toBeInTheDocument();
  });

  it('clears a task after admin access is revoked during paging', async () => {
    vi.mocked(getAdminConversation)
      .mockResolvedValueOnce({ ...detail(), next_cursor: 'older' })
      .mockRejectedValueOnce(new APIError('FORBIDDEN', 'Denied', 403));
    render(<Detail />);
    await screen.findByRole('link', { name: 'Turn 3' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('Fix login')).not.toBeInTheDocument();
  });

  it('says how the latest turn ended, how many turns there are, and gives each its result and agent', async () => {
    render(<Detail />);
    const head = (await screen.findByRole('heading', { name: 'Fix login' })).closest('header')!;
    expect(head).toHaveTextContent('Done');
    expect(head).not.toHaveTextContent('Idle');
    const section = screen.getByRole('region', { name: 'Turns' });
    expect(section).toHaveTextContent(/^Turns3/);
    expect(
      within(section)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Turn', 'Result', 'Agent', 'Tool calls', 'Created']);
    expect(within(section).getAllByText('Claude Code').length).toBeGreaterThan(0);
    expect(within(section).getAllByTitle(/^job-/)).toHaveLength(3);
  });
});
