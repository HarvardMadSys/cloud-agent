// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Setup notices have their own tests; this page uses a configured deployment.
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({
    pages: [],
    documents: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import type { AdminConversationMatch, AdminConversationsPage } from '@/lib/api/adminConversations';
import { getAdminConversations } from '@/lib/api/adminConversations';
import { getAdminRuns } from '@/lib/api/adminRuns';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { APIError } from '@/lib/utils/errors';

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
const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(context.query),
  useParams: () => ({ threadId: context.threadId }),
}));
vi.mock('@/lib/api/adminConversations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConversations')>()),
  getAdminConversations: vi.fn(),
}));
vi.mock('@/lib/api/adminRuns', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminRuns')>()),
  getAdminRuns: vi.fn(),
  getAdminRunCounts: vi.fn(() => new Promise(() => {})),
}));

import { openAbout } from '../aboutTestFixtures';
import ActivityPage from './page';
import { chooseOption } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';
import { holdFrames } from '@/test/heldFrames';
import { inYear } from '@/test/inYear';
import { fakePollTimers } from '@/test/pollTimers';

inYear(2026);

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
beforeEach(() => {
  vi.clearAllMocks();
  Object.assign(context, { user: 'admin', query: '', threadId: 'thread-1' });
  vi.mocked(getAdminConversations).mockResolvedValue(page());
  vi.mocked(getAdminRuns).mockResolvedValue({ runs: [], next_cursor: null, since, until });
});
afterEach(cleanup);

describe('a long page of tasks', () => {
  const rows = Array.from({ length: 50 }, (_, index) =>
    conversation({
      thread_id: `thread-${index}`,
      title: `Task ${index}`,
      user_id: `owner-${index}`,
    }),
  );
  const drawn = () => screen.queryAllByRole('link', { name: /^Task \d+$/ }).length;

  it('draws a screenful with the answer and the rest over the next frames, in a table of full length', async () => {
    vi.mocked(getAdminConversations).mockResolvedValue(page(rows, 'cursor'));
    vi.mocked(lookupAccounts).mockClear();
    const nextFrame = holdFrames();
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Task 0' });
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
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Task 14' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more tasks' }));
    await screen.findByRole('link', { name: 'Task 15' });
    expect(screen.getAllByRole('row')).toHaveLength(46);
    while (drawn() < 45) await nextFrame();
    expect(screen.queryByRole('button', { name: /Load/ })).not.toBeInTheDocument();
  });
});

describe('the tasks of Activity', () => {
  it('names a task by its title and links it with the window it was found in', async () => {
    render(<ActivityPage />);
    const link = await screen.findByRole('link', { name: 'Fix login' });
    const target = new URL(link.getAttribute('href')!, 'http://test');
    expect(target.pathname).toBe('/admin/sessions/thread-1');
    expect(target.searchParams.get('since')).toBe(since);
    const row = within(link.closest('tr')!);
    expect(row.getByText('model-b').closest('td')).toHaveTextContent('Claude Code');
    expect(row.getByRole('cell', { name: '3' })).toBeInTheDocument();
    const filters = vi.mocked(getAdminConversations).mock.calls[0][0];
    expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86400000);
  });

  it.each([
    ['running', 'succeeded', 'Running'],
    ['queued', 'queued', 'Waiting'],
    ['failed', 'failed', 'Failed'],
    // A task that rests has the result of its latest turn.
    ['idle', 'succeeded', 'Done'],
    ['idle', 'cancelled', 'Cancelled'],
  ])('says how a task stands: %s after a turn that %s is %s', async (state, latest, word) => {
    vi.mocked(getAdminConversations).mockResolvedValue(
      page([conversation({ state, latest_turn_state: latest })]),
    );
    render(<ActivityPage />);
    const row = (await screen.findByRole('link', { name: 'Fix login' })).closest('tr')!;
    expect(within(row).getByRole('cell', { name: new RegExp(`^${word}$`, 'i') })).toBeVisible();
  });

  it('keeps tasks with one title apart, and says which has none and why', async () => {
    vi.mocked(getAdminConversations).mockResolvedValue(
      page([
        conversation(),
        conversation({ thread_id: 'thread-2', archived_at: until }),
        conversation({ thread_id: 'thread-3', title: null, deleted_at: until }),
      ]),
    );
    render(<ActivityPage />);
    expect(await screen.findAllByRole('link', { name: 'Fix login' })).toHaveLength(2);
    expect(screen.getByText(/Archived/)).toHaveTextContent('repo · Archived');
    expect(screen.getByText(/Deleted by user/)).toBeInTheDocument();
    const untitled = screen.getByRole('link', { name: 'Untitled' });
    expect(untitled.getAttribute('href')).toContain('/admin/sessions/thread-3?');
    expect(screen.getByText('Untitled')).toHaveAttribute(
      'title',
      expect.stringContaining('never one taken from the prompt'),
    );
    // Its ID tells it from the others without one.
    expect(untitled.closest('tr')).toHaveTextContent('Untitledthread-3 · ');
  });

  it('preserves usage filters, a fixed window, and pagination in the links of tasks', async () => {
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
    render(<ActivityPage />);
    const link = await screen.findByRole('link', { name: 'Fix login' });
    // The period names the days of a linked window, in UTC as Usage's are, and its ends on hover.
    expect(screen.getByLabelText('Period')).toHaveTextContent('10 Sep to 17 Sep');
    expect(screen.getByLabelText('Period')).toHaveAttribute(
      'title',
      expect.stringMatching(/\nSep 10, 2026, 8:00:00\sAM UTC to Sep 17, 2026, 8:00:00\sAM UTC$/),
    );
    for (const filter of ['User', 'Repository', 'Agent', 'Model']) {
      expect(screen.getByRole('button', { name: new RegExp(`^Remove.*${filter}`) })).toBeVisible();
    }
    expect(screen.getByRole('button', { name: 'Filter 4' })).toBeInTheDocument();
    const params = new URL(link.getAttribute('href')!, 'http://test').searchParams;
    expect(Object.fromEntries(params)).toEqual(
      Object.fromEntries(new URLSearchParams(context.query)),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show more tasks' }));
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
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more tasks' }));
    fireEvent.click(screen.getByRole('button', { name: 'Failed' }));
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

  it('says what is wrong with a broken link, until something else is chosen', async () => {
    context.query = 'since=2026-09-01';
    render(<ActivityPage />);
    expect(screen.getByRole('alert')).toHaveTextContent('missing one end of its window');
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    expect(getAdminConversations).not.toHaveBeenCalled();
    chooseOption(screen.getByLabelText('Period'), 'Last 30 days');
    expect(await screen.findByRole('link', { name: 'Fix login' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows empty results and recovers a failed initial request on retry', async () => {
    vi.mocked(getAdminConversations)
      .mockRejectedValueOnce(new Error('Try again'))
      .mockResolvedValueOnce(page([]));
    render(<ActivityPage />);
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button', { name: /Try again|Retry/ }));
    expect(await screen.findByText('No tasks in the last 7 days.')).toBeInTheDocument();
  });

  it('clears cross-user rows on a denied later page', async () => {
    vi.mocked(getAdminConversations)
      .mockResolvedValueOnce(page([conversation()], 'next'))
      .mockRejectedValueOnce(new APIError('FORBIDDEN', 'Denied', 403));
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Show more tasks' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('Fix login')).not.toBeInTheDocument();
  });

  it('reloads a new query and ignores the old request', async () => {
    const pending = deferred<AdminConversationsPage>();
    vi.mocked(getAdminConversations).mockReturnValueOnce(pending.promise);
    const view = render(<ActivityPage />);
    context.query = new URLSearchParams({ since, until, model: 'new-model' }).toString();
    view.rerender(<ActivityPage />);
    await screen.findByRole('link', { name: 'Fix login' });
    expect(vi.mocked(getAdminConversations).mock.lastCall![0].model).toBe('new-model');
    await act(async () => pending.resolve(page([conversation({ title: 'Stale' })])));
    expect(screen.queryByText('Stale')).not.toBeInTheDocument();
  });

  it('names a task without a repository Scratch, as its owner sees it', async () => {
    vi.mocked(getAdminConversations).mockResolvedValue(page([conversation({ repo: null })]));
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Fix login' });
    expect(screen.getByText('Scratch')).toHaveAttribute('title', 'Scratch');
  });

  it("names a project's task after the project, with its repositories", async () => {
    const project = conversation({
      repo: null,
      project_name: 'Checkout',
      project_repositories: ['org/api', 'org/web'],
    });
    vi.mocked(getAdminConversations).mockResolvedValue(page([project]));
    render(<ActivityPage />);
    expect(await screen.findByText('Checkout')).toHaveAttribute(
      'title',
      'Project Checkout: org/api, org/web',
    );
  });
});

it('reads the tasks again while one of them runs, and no more once it rests', async () => {
  fakePollTimers();
  onTestFinished(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const pass = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));
  const task = { state: 'running', latest_turn_state: 'running' };
  vi.mocked(getAdminConversations).mockResolvedValue(page([conversation(task)]));
  render(<ActivityPage />);
  const link = await screen.findByRole('link', { name: 'Fix login' });
  expect(link.closest('tr')).toHaveTextContent('running');
  vi.mocked(getAdminConversations).mockResolvedValue(page());
  await pass(10_000);
  expect(link.closest('tr')).not.toHaveTextContent('running');
  await pass(60_000);
  expect(getAdminConversations).toHaveBeenCalledTimes(2);
});

describe('what the tasks are held to', () => {
  it('says that a result is that of one of its turns', async () => {
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
    expect(
      within(openAbout('Result')).getByText(/one of its turns in the period has this result/),
    ).toBeInTheDocument();
  });

  it('names the turn that a filter found, where the task has another result by now', async () => {
    context.query = 'days=7&state=failed';
    vi.mocked(getAdminConversations).mockResolvedValue(
      page([
        conversation({ last_matching_turn_at: new Date(Date.now() - 3 * 3_600_000).toISOString() }),
        conversation({ thread_id: 'thread-2', title: 'Fails now', latest_turn_state: 'failed' }),
      ]),
    );
    render(<ActivityPage />);
    const result = async (name: string) => {
      const row = (await screen.findByRole('link', { name })).closest('tr')!;
      return within(row).getAllByRole('cell')[1];
    };
    expect(await result('Fix login')).toHaveTextContent(/^DoneFailed turn 3h ago$/i);
    expect(await result('Fails now')).toHaveTextContent(/^Failed$/i);
  });

  it('has a menu in each row, with filters by what the row has', async () => {
    render(<ActivityPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Actions for Fix login' }));
    expect(screen.getAllByRole('menuitem').map((item) => item.textContent)).toEqual([
      'Show only this user',
      'Show only this agent',
      'Open user',
    ]);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Show only this agent' }));
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminConversations).mock.lastCall![0]).toMatchObject({
      runtime: 'claude-code',
    });
  });

  it('goes along to the turns and back', async () => {
    render(<ActivityPage />);
    await screen.findByRole('link', { name: 'Fix login' });
    fireEvent.click(screen.getByRole('button', { name: 'Failed' }));
    chooseOption(screen.getByLabelText('Period'), 'Last 30 days');
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(3));
    const selection = vi.mocked(getAdminConversations).mock.lastCall![0];
    expect(getAdminRuns).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Turns' }));
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(1));
    // The same turns, one in each row.
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toEqual(selection);
    expect(screen.getByRole('button', { name: 'Failed', pressed: true })).toBeInTheDocument();
    expect(screen.getByLabelText('Period')).toHaveTextContent('Last 30 days');

    fireEvent.click(screen.getByRole('button', { name: 'Tasks' }));
    await waitFor(() => expect(getAdminConversations).toHaveBeenCalledTimes(4));
    expect(vi.mocked(getAdminConversations).mock.lastCall![0]).toEqual(selection);
  });
});
