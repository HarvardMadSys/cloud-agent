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
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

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
import List from './page';
import Detail from './[threadId]/page';
import ActivityList from '../activity/page';
import SessionList from '../sessions/page';
import SessionDetail from '../sessions/[threadId]/page';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { countReads } from '@/test/countReads';
import { deferred } from '@/test/deferred';
import { holdFrames } from '@/test/heldFrames';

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

describe('a long page of sessions', () => {
  const rows = Array.from({ length: 50 }, (_, index) =>
    conversation({
      thread_id: `thread-${index}`,
      title: `Session ${index}`,
      user_id: `owner-${index}`,
    }),
  );
  const drawn = () => screen.queryAllByRole('link', { name: /^Session \d+$/ }).length;

  it('draws a screenful with the answer and the rest over the next frames, in a table of full length', async () => {
    vi.mocked(getAdminConversations).mockResolvedValue(page(rows, 'cursor'));
    vi.mocked(lookupAccounts).mockClear();
    const nextFrame = holdFrames();
    render(<ActivityList />);
    await screen.findByRole('link', { name: 'Session 0' });
    const seen = [drawn()];
    const inTable = screen.getAllByRole('row');
    expect(inTable).toHaveLength(51);
    while (drawn() < 50) {
      await nextFrame();
      expect(drawn()).toBeGreaterThan(seen.at(-1)!);
      seen.push(drawn());
    }
    expect(seen).toEqual([20, 30, 40, 50]);
    // The same rows, now with their cells: a row put in or taken out would restyle the table.
    expect(screen.getAllByRole('row')).toEqual(inTable);
    // Every row's user in one lookup.
    expect(lookupAccounts).toHaveBeenCalledTimes(1);
    expect(vi.mocked(lookupAccounts).mock.calls[0][0]).toHaveLength(50);
  });

  it('draws only the rows Show more brings', async () => {
    vi.mocked(getAdminConversations).mockResolvedValueOnce(page(rows.slice(0, 15), 'cursor'));
    vi.mocked(getAdminConversations).mockResolvedValueOnce(page(rows.slice(15, 45)));
    const nextFrame = holdFrames();
    render(<ActivityList />);
    await screen.findByRole('link', { name: 'Session 14' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more sessions' }));
    await screen.findByRole('link', { name: 'Session 15' });
    expect(screen.getAllByRole('row')).toHaveLength(46);
    while (drawn() < 45) await nextFrame();
    expect(screen.queryByRole('button', { name: /Load/ })).not.toBeInTheDocument();
  });

  it('says how long ago each session was active as of the last page, drawing again only the rows whose words change', async () => {
    const start = Date.parse(until);
    const clock = vi.spyOn(Date, 'now').mockReturnValue(start);
    onTestFinished(() => clock.mockRestore());
    const ago = (minutes: number) => new Date(start - minutes * 60_000).toISOString();
    const recent = countReads({ ...rows[0], last_activity_at: ago(5) }, 'title');
    const older = countReads({ ...rows[1], last_activity_at: ago(3 * 1440) }, 'title');
    vi.mocked(getAdminConversations).mockResolvedValueOnce(
      page([recent.object, older.object, ...rows.slice(2, 15)], 'cursor'),
    );
    vi.mocked(getAdminConversations).mockResolvedValueOnce(page(rows.slice(15, 45)));
    const nextFrame = holdFrames();
    render(<ActivityList />);
    const row = (name: string) => screen.getByRole('link', { name }).closest('tr')!;
    await screen.findByRole('link', { name: 'Session 0' });
    expect(row('Session 0')).toHaveTextContent('5m ago');
    expect(row('Session 1')).toHaveTextContent('3d ago');
    recent.reads = older.reads = 0;

    clock.mockReturnValue(start + 3_600_000);
    fireEvent.click(screen.getByRole('button', { name: 'Show more sessions' }));
    await screen.findByRole('link', { name: 'Session 15' });
    expect(row('Session 0')).toHaveTextContent('1h ago');
    expect(recent.reads).toBeGreaterThan(0);
    recent.reads = 0;
    while (drawn() < 45) await nextFrame();
    expect(row('Session 1')).toHaveTextContent('3d ago');
    expect([recent.reads, older.reads]).toEqual([0, 0]);
  });
});

describe('session navigation', () => {
  it('opens at /admin/activity, makes a titled session the row identity and separates state from turn results', async () => {
    render(<ActivityList />);
    expect(await screen.findByRole('heading', { name: 'Sessions' })).toBeInTheDocument();
    const link = await screen.findByRole('link', { name: 'Fix login' });
    const target = new URL(link.getAttribute('href')!, 'http://test');
    expect(target.pathname).toBe('/admin/sessions/thread-1');
    expect(target.searchParams.get('since')).toBe(since);
    // The session ID is the title's tooltip rather than a line of its own.
    expect(link).toHaveAttribute('title', 'thread-1');
    expect(screen.queryByText('job-3')).not.toBeInTheDocument();
    expect(screen.getByText('idle')).toBeInTheDocument();
    expect(screen.queryByText('succeeded', { selector: 'span' })).not.toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '3' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'CPU' })).not.toBeInTheDocument();
    // A turn is reached through its session; there is no second run list.
    expect(screen.queryByRole('link', { name: /execution records/i })).not.toBeInTheDocument();
    const filters = vi.mocked(getAdminConversations).mock.calls[0][0];
    expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86400000);
  });

  it('opens the session list at /admin/sessions', async () => {
    render(<SessionList />);
    expect(await screen.findByRole('heading', { name: 'Sessions' })).toBeInTheDocument();
    await screen.findByRole('link', { name: 'Fix login' });
  });

  it('falls back to the session ID and keeps sessions with identical titles separate', async () => {
    vi.mocked(getAdminConversations).mockResolvedValue(
      page([
        conversation(),
        conversation({ thread_id: 'thread-2' }),
        conversation({ thread_id: 'thread-3', title: null }),
      ]),
    );
    render(<List />);
    expect(await screen.findAllByRole('link', { name: 'Fix login' })).toHaveLength(2);
    expect(screen.getByRole('link', { name: 'thread-3' }).getAttribute('href')).toContain(
      '/admin/sessions/thread-3?',
    );
  });

  it('names a session without a repository Scratch, as its owner sees it', async () => {
    vi.mocked(getAdminConversations).mockResolvedValue(page([conversation({ repo: null })]));
    render(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    expect(screen.getByText('Scratch')).toHaveAttribute('title', 'Scratch');
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: conversation({ repo: null }),
    });
    render(<Detail />);
    await screen.findByRole('heading', { name: 'Fix login' });
    expect(screen.getByText('None (Scratch)')).toBeInTheDocument();
  });

  it("names a project's session after the project, with its repositories", async () => {
    const project = conversation({
      repo: null,
      project_name: 'Checkout',
      project_repositories: ['org/api', 'org/web'],
    });
    vi.mocked(getAdminConversations).mockResolvedValue(page([project]));
    render(<List />);
    expect(await screen.findByText('Checkout')).toHaveAttribute(
      'title',
      'Project Checkout: org/api, org/web',
    );
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue({ ...detail(), conversation: project });
    render(<Detail />);
    expect(await screen.findByText('Project Checkout: org/api, org/web')).toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: { ...project, title: null },
    });
    render(<Detail />);
    expect(await screen.findByRole('heading', { name: 'Session in Checkout' })).toBeInTheDocument();
  });

  it('heads a session with its title and its ID once, which a button copies', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    render(<Detail />);
    // Until the session is read, the page is named for what it is.
    expect(screen.getByRole('heading', { level: 1, name: 'Session details' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { level: 1, name: 'Fix login' })).toBeInTheDocument();
    expect(screen.getAllByText('thread-1')).toHaveLength(1);
    expect(screen.queryByText(/titles taken from the owner/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Copy session ID' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('thread-1'));
    expect(await screen.findByText('session ID copied')).toHaveAttribute('role', 'status');
    vi.unstubAllGlobals();
  });

  it('names a session whose title came from its prompt by its repository, not its ID twice', async () => {
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: conversation({ title: null }),
    });
    render(<Detail />);
    expect(await screen.findByRole('heading', { name: 'Session in org/repo' })).toBeInTheDocument();
    expect(screen.getAllByText('thread-1')).toHaveLength(1);
    expect(
      within(openAbout('Session in org/repo')).getByText(/titles taken from the owner/),
    ).toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue({
      ...detail(),
      conversation: conversation({ title: null, repo: null }),
    });
    render(<SessionDetail />);
    expect(await screen.findByRole('heading', { name: 'Scratch session' })).toBeInTheDocument();
  });

  it('preserves usage filters, a fixed window, and pagination in session links', async () => {
    context.query = new URLSearchParams({
      since,
      until,
      user_id: 'owner',
      repo: 'org/repo',
      model: 'model-a',
      runtime: 'claude-code',
    }).toString();
    vi.mocked(getAdminConversations)
      .mockResolvedValueOnce(page([conversation()], 'next'))
      .mockResolvedValue(page([conversation({ thread_id: 'thread-2', title: 'Second chat' })]));
    render(<List />);
    const link = await screen.findByRole('link', { name: 'Fix login' });
    // A linked window is no preset, so the toolbar names its days, in UTC as
    // Usage's are, and its exact ends on hover.
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Custom');
    expect(screen.getByText('Sep 10 – Sep 17 UTC')).toHaveAttribute(
      'title',
      expect.stringMatching(/\nSep 10, 2026, 8:00:00\sAM UTC – Sep 17, 2026, 8:00:00\sAM UTC$/),
    );
    // The user filter shows the user the link arrived with; no control shows
    // the other identities, so they are stated.
    const toolbar = within(screen.getByRole('group', { name: 'Filters' }));
    expect(toolbar.getByRole('button', { name: 'Remove the user filter' })).toBeInTheDocument();
    expect(toolbar.getByTitle('owner')).toHaveTextContent('owner');
    // A list of one user's sessions offers no row button to narrow it further.
    expect(screen.queryByRole('button', { name: 'Show only owner' })).not.toBeInTheDocument();
    expect(
      screen.getByText('Repository: org/repo · Agent: claude-code · Model: model-a'),
    ).toBeInTheDocument();
    const params = new URL(link.getAttribute('href')!, 'http://test').searchParams;
    expect(Object.fromEntries(params)).toEqual(
      Object.fromEntries(new URLSearchParams(context.query)),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show more sessions' }));
    await screen.findByRole('link', { name: 'Second chat' });
    expect(getAdminConversations).toHaveBeenLastCalledWith(
      expect.objectContaining({ since, until, cursor: 'next', model: 'model-a' }),
      expect.any(AbortSignal),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(3));
    expect(vi.mocked(getAdminConversations).mock.lastCall![0]).toMatchObject({
      since,
      until,
      model: 'model-a',
    });
    expect(vi.mocked(getAdminConversations).mock.lastCall![0].cursor).toBeUndefined();
  });

  it('keeps a linked one-day window when changing turn result and discards stale pages', async () => {
    const dayEnd = '2026-09-11T08:00:00Z';
    context.query = new URLSearchParams({ since, until: dayEnd, model: 'model-a' }).toString();
    const pending = deferred<AdminConversationsPage>();
    vi.mocked(getAdminConversations)
      .mockResolvedValueOnce(page([conversation()], 'next'))
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(page([conversation({ title: 'Failed conversation' })]));
    render(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more sessions' }));
    chooseOption(screen.getByLabelText('Turn result'), 'Has a turn that failed');
    await screen.findByRole('link', { name: 'Failed conversation' });
    expect(vi.mocked(getAdminConversations).mock.lastCall![0]).toMatchObject({
      since,
      until: dayEnd,
      model: 'model-a',
      state: 'failed',
    });
    expect(vi.mocked(getAdminConversations).mock.calls[1][1]?.aborted).toBe(true);
    await act(async () => pending.resolve(page([conversation({ title: 'Stale' })])));
    expect(screen.queryByText('Stale')).not.toBeInTheDocument();
  });

  it.each(['since=2026-09-01'])('rejects broken filter links: %s', async (query) => {
    context.query = query;
    render(<List />);
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(getAdminConversations).not.toHaveBeenCalled();
  });

  it('shows empty results and recovers a failed initial request on retry', async () => {
    vi.mocked(getAdminConversations)
      .mockRejectedValueOnce(new Error('Try again'))
      .mockResolvedValueOnce(page([]));
    render(<List />);
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('No sessions match these filters.')).toBeInTheDocument();
  });

  it('clears cross-user rows on a denied later page', async () => {
    vi.mocked(getAdminConversations)
      .mockResolvedValueOnce(page([conversation()], 'next'))
      .mockRejectedValueOnce(new APIError('FORBIDDEN', 'Denied', 403));
    render(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more sessions' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('Fix login')).not.toBeInTheDocument();
  });

  it('reloads a new query and ignores the old request', async () => {
    const pending = deferred<AdminConversationsPage>();
    vi.mocked(getAdminConversations).mockReturnValueOnce(pending.promise);
    const view = render(<List />);
    context.query = new URLSearchParams({ since, until, model: 'new-model' }).toString();
    view.rerender(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    expect(vi.mocked(getAdminConversations).mock.lastCall![0].model).toBe('new-model');
    await act(async () => pending.resolve(page([conversation({ title: 'Stale' })])));
    expect(screen.queryByText('Stale')).not.toBeInTheDocument();
  });
});

describe('session filters', () => {
  it('says the result filter lists sessions with a turn that has the result', async () => {
    render(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    expect(screen.getByLabelText('Turn result')).toHaveTextContent('All sessions');
    expect(optionNames(screen.getByLabelText('Turn result'))).toEqual([
      'All sessions',
      'Has a turn that is queued',
      'Has a turn that is running',
      'Has a turn that succeeded',
      'Has a turn that failed',
      'Has a turn that was cancelled',
    ]);
  });

  it('narrows the sessions to the user of a row', async () => {
    render(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Show only owner' }));
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminConversations).mock.lastCall![0]).toMatchObject({
      user_id: 'owner',
    });
    expect(
      within(screen.getByRole('group', { name: 'Filters' })).getByRole('button', {
        name: 'Remove the user filter',
      }),
    ).toBeVisible();
    expect(new URLSearchParams(window.location.search).get('user_id')).toBe('owner');
  });
});

describe('level switch', () => {
  it('switches between sessions and turns without losing the selection', async () => {
    render(<List />);
    await screen.findByRole('link', { name: 'Fix login' });
    expect(screen.getByRole('button', { name: 'Sessions', pressed: true })).toBeInTheDocument();
    chooseOption(screen.getByLabelText('Turn result'), 'Has a turn that failed');
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(3));
    const selection = vi.mocked(getAdminConversations).mock.lastCall![0];
    expect(getAdminRuns).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Turns' }));
    expect(screen.getByRole('button', { name: 'Turns', pressed: true })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Level' })).toHaveAttribute(
      'title',
      'Turns created in the selected window from every session, newest first.',
    );
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(1));
    // The same turns, read one per row: the window and the result carry over.
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toEqual(selection);
    expect(screen.getByLabelText('Turn result')).toHaveTextContent('failed');
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 30 days');

    fireEvent.click(screen.getByRole('button', { name: 'Sessions' }));
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(4));
    expect(vi.mocked(getAdminConversations).mock.lastCall![0]).toEqual(selection);
  });
});

describe('session turns', () => {
  it('links the session’s user to their account page', async () => {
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
    expect(screen.getByRole('link', { name: 'All sessions' })).toHaveAttribute(
      'href',
      `/admin/activity?${context.query}`,
    );
  });

  describe('in New York', () => {
    inTimeZone('America/New_York');

    it("prints the session's times in local time and in UTC, with no hover needed", async () => {
      render(<Detail />);
      await screen.findByRole('heading', { name: 'Fix login' });
      const value = (label: string) =>
        screen.getByText(label, { selector: 'dt' }).nextElementSibling;
      expect(value('Created')).toHaveTextContent('Sep 10, 2026, 4:00:00 AM EDT');
      expect(value('Created')).toHaveTextContent('Sep 10, 2026, 8:00:00 AM UTC');
      expect(value('Last activity')).toHaveTextContent('Sep 17, 2026, 4:00:00 AM EDT');
      expect(value('Last activity')).toHaveTextContent('Sep 17, 2026, 8:00:00 AM UTC');
    });
  });

  it('opens a session at its /admin/sessions address with the entire history, not the list default window', async () => {
    render(<SessionDetail />);
    await screen.findByRole('heading', { name: 'Fix login' });
    await screen.findByRole('link', { name: 'Turn 1' });
    expect(screen.getByRole('link', { name: 'All sessions' })).toHaveAttribute(
      'href',
      '/admin/activity',
    );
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
    expect(screen.getByRole('link', { name: /Inherited/ })).toHaveAttribute(
      'href',
      '/admin/runs/original-job',
    );
    expect(getAdminConversation).toHaveBeenLastCalledWith(
      'thread-1',
      { cursor: 'older' },
      expect.any(AbortSignal),
    );
  });

  it('clears the previous session and aborts older-turn reads when navigating', async () => {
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

  it('clears a session after admin access is revoked during paging', async () => {
    vi.mocked(getAdminConversation)
      .mockResolvedValueOnce({ ...detail(), next_cursor: 'older' })
      .mockRejectedValueOnce(new APIError('FORBIDDEN', 'Denied', 403));
    render(<Detail />);
    await screen.findByRole('link', { name: 'Turn 3' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more turns' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('Fix login')).not.toBeInTheDocument();
  });
});
