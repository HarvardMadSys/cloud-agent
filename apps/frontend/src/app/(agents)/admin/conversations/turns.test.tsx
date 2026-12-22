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
import { useSyncExternalStore } from 'react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { countReads } from '@/test/countReads';
import { holdFrames } from '@/test/heldFrames';
import type { AgentAccessApi } from '@/lib/api/session';
import type { AdminRun, AdminRunsPage, RunResourceSummaryApi } from '@/lib/api/adminRuns';
import { APIError } from '@/lib/utils/errors';

// The turn level of the Sessions tab, opened the way a link opens it. The
// applied window comes from the URL, so a usage deep link can open this list
// on exactly the cohort it was aggregated from. The store notifies its
// subscribers, which is how a real URL change re-renders the mounted page.
const auth = vi.hoisted(() => ({ access: undefined as AgentAccessApi | undefined, id: 'admin-1' }));
const search = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  return {
    value: '',
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    read: () => search.value,
    set(next: string) {
      search.value = next;
      for (const listener of listeners) listener();
    },
  };
});
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: auth.id, role: 'admin', agent_access: auth.access } } }),
}));
vi.mock('@/components/providers/AuthProvider', async () => {
  const actual = await vi.importActual<typeof import('@/components/providers/AuthProvider')>(
    '@/components/providers/AuthProvider',
  );
  return { ...actual };
});
// The user filter names the applied user through the account search.
vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(async () => ({ accounts: [], total: 0 })),
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({}),
  useSearchParams: () => {
    const query = useSyncExternalStore(search.subscribe, search.read);
    return new URLSearchParams(query ? `level=turns&${query}` : 'level=turns');
  },
}));
vi.mock('@/lib/api/adminRuns', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminRuns')>()),
  getAdminRuns: vi.fn(),
}));
vi.mock('@/lib/api/adminConversations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConversations')>()),
  getAdminConversations: vi.fn(),
}));

import { getAdminRuns } from '@/lib/api/adminRuns';
import { getAdminConversations } from '@/lib/api/adminConversations';
import SessionsPage from './page';
import { formatMemoryBytes } from '../runs/presentTurnResources';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { deferred } from '@/test/deferred';

function run(overrides: Partial<AdminRun> = {}): AdminRun {
  return {
    id: 'job-1',
    title: 'Inspect parser',
    thread_id: 'thread-1',
    turn_no: 2,
    user_id: 'other-user',
    repo: 'org/repo',
    runtime: 'claude-code',
    model: 'model-a',
    reasoning_effort: null,
    execution_profile: 'untrusted-kata-v1',
    state: 'succeeded',
    created_at: '2026-09-10T08:00:00Z',
    updated_at: '2026-09-10T08:02:00Z',
    hosts: ['host-a'],
    physical_hosts: ['host-a'],
    tool_calls: 1,
    resource_summary: null,
    ...overrides,
  };
}

function page(runs = [run()], next: string | null = null): AdminRunsPage {
  return { runs, next_cursor: next, since: '2026-09-03T08:00:00Z', until: '2026-09-10T08:00:00Z' };
}

/** The compact per-turn resource projection the Turns list reads. */
function runSummary(overrides: Partial<RunResourceSummaryApi> = {}): RunResourceSummaryApi {
  return {
    cpu_usec: 80_000_000,
    memory_peak_bytes: 1_288_490_189,
    state: 'final',
    observed_through_ms: 130_000,
    cpu: { status: 'available', reason_codes: [] },
    memory: { status: 'available', reason_codes: [] },
    storage_io: { status: 'unavailable', reason_codes: ['filesystem_attribution_unverified'] },
    attempts_measured: 1,
    attempts_total: 1,
    ...overrides,
  };
}

/**
 * The list row whose accessible name starts with the run's link text.
 *
 * Queried this way because a resource cell must be asserted inside the row it
 * belongs to: "80 CPU-s appears somewhere" would also pass for a stale cell.
 */
function row(runId: string): HTMLElement {
  // The turn's link carries its run ID as its tooltip; the row is its row.
  return screen.getByTitle(runId).closest('tr')!;
}

beforeEach(() => {
  vi.clearAllMocks();
  search.value = '';
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  auth.id = 'admin-1';
  vi.mocked(getAdminRuns).mockResolvedValue(page());
});
afterEach(cleanup);

describe('turn level', () => {
  it('draws a long page a screenful first, in a table of full length', async () => {
    const runs = Array.from({ length: 50 }, (_, index) =>
      run({ id: `job-${index}`, turn_no: index }),
    );
    vi.mocked(getAdminRuns).mockResolvedValue(page(runs));
    const nextFrame = holdFrames();
    render(<SessionsPage />);
    await screen.findByTitle('job-0');
    const drawn = () => screen.queryAllByRole('link', { name: /^Turn \d+$/ }).length;
    expect(drawn()).toBe(20);
    const inTable = screen.getAllByRole('row');
    expect(inTable).toHaveLength(51);
    while (drawn() < 50) await nextFrame();
    expect(screen.getAllByRole('row')).toEqual(inTable);
  });

  it('says how long ago each turn started as of the last page, drawing again only the rows whose words change', async () => {
    const start = Date.parse('2026-09-10T08:00:00Z');
    const clock = vi.spyOn(Date, 'now').mockReturnValue(start);
    onTestFinished(() => clock.mockRestore());
    const at = (index: number, minutes: number) =>
      run({
        id: `job-${index}`,
        turn_no: index,
        created_at: new Date(start - minutes * 60_000).toISOString(),
      });
    const recent = countReads(at(0, 5), 'title');
    const older = countReads(at(1, 3 * 1440), 'title');
    vi.mocked(getAdminRuns).mockResolvedValueOnce(page([recent.object, older.object], 'cursor'));
    vi.mocked(getAdminRuns).mockResolvedValueOnce(
      page(Array.from({ length: 30 }, (_, index) => at(index + 2, 5))),
    );
    const nextFrame = holdFrames();
    render(<SessionsPage />);
    await screen.findByTitle('job-0');
    expect(row('job-0')).toHaveTextContent('5m ago');
    expect(row('job-1')).toHaveTextContent('3d ago');
    recent.reads = older.reads = 0;

    clock.mockReturnValue(start + 3_600_000);
    fireEvent.click(screen.getByRole('button', { name: 'Load more turns' }));
    await screen.findByTitle('job-2');
    expect(row('job-0')).toHaveTextContent('1h ago');
    expect(recent.reads).toBeGreaterThan(0);
    recent.reads = 0;
    while (!screen.queryByTitle('job-31')) await nextFrame();
    expect(row('job-1')).toHaveTextContent('3d ago');
    expect([recent.reads, older.reads]).toEqual([0, 0]);
  });

  it('displays physical hosts and counts machines instead of runner deployments', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(
      page([run({ hosts: ['gpu-box', 'gpu-box-kata'], physical_hosts: ['gpu-box'] })]),
    );
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    // The server's name, as the Servers page gives it; its host IDs on hover.
    expect(screen.getByTitle('gpu-box · host ID gpu-box-kata')).toHaveTextContent('gpu-box');
    expect(screen.queryByText('gpu-box-kata')).not.toBeInTheDocument();
    expect(screen.queryByText('+1')).not.toBeInTheDocument();
  });

  it('says a turn has no title, and why, instead of leaving a gap', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ title: null })]));
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    expect(within(row('job-1')).getByText('Untitled')).toHaveAttribute(
      'title',
      expect.stringContaining('never one taken from the prompt'),
    );
  });

  it('narrows the list to the user of a row, as the user filter does', async () => {
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    fireEvent.click(within(row('job-1')).getByRole('button', { name: 'Show only other-user' }));
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({ user_id: 'other-user' });
    expect(new URLSearchParams(window.location.search).get('user_id')).toBe('other-user');
    const controls = within(screen.getByRole('group', { name: 'Filters' }));
    expect(controls.getByTitle('other-user')).toHaveTextContent('other-user');
    // The list shows only that user now, so its rows offer nothing to narrow.
    await screen.findByTitle('job-1');
    expect(
      within(row('job-1')).queryByRole('button', { name: 'Show only other-user' }),
    ).not.toBeInTheDocument();

    fireEvent.click(controls.getByRole('button', { name: 'Remove the user filter' }));
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(3));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0].user_id).toBeUndefined();
  });

  it('counts tool calls in English, as the page is, in a German browser', async () => {
    setBrowserNumberLocale('de-DE');
    vi.mocked(getAdminRuns).mockResolvedValue(page([run({ tool_calls: 1_234 })]));
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    expect(within(row('job-1')).getByTitle('1,234')).toHaveTextContent(/^1,234$/);
  });

  it('shows the number of additional physical machines', async () => {
    vi.mocked(getAdminRuns).mockResolvedValue(
      page([
        run({ hosts: ['runner-a', 'runner-b', 'runner-c'], physical_hosts: ['box-a', 'box-b'] }),
      ]),
    );
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    expect(
      screen.getByTitle('box-a, box-b · host IDs runner-a, runner-b, runner-c'),
    ).toBeInTheDocument();
    expect(screen.getByText('+1')).toBeInTheDocument();
  });

  it.each<AgentAccessApi | undefined>([
    undefined,
    { allowed: false, permissions: ['agent.admin'] },
    { allowed: true, permissions: ['agent.use'] },
  ])('does not fetch cross-user data without a current admin permission: %j', (access) => {
    auth.access = access;
    render(<SessionsPage />);
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    expect(getAdminRuns).not.toHaveBeenCalled();
  });

  it('defaults to turns in an anchored seven-day window and exposes working admin sections', async () => {
    render(<SessionsPage />);
    expect(await screen.findByTitle('job-1')).toHaveAttribute('href', '/admin/runs/job-1');
    // Turns, not sessions: nothing is read at the session level.
    expect(screen.getByRole('button', { name: 'Turns', pressed: true })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sessions', pressed: false })).toBeInTheDocument();
    expect(getAdminConversations).not.toHaveBeenCalled();
    // One line per turn: its number and its session, the run ID one hover away.
    expect(screen.getByTitle('job-1')).toHaveTextContent('Turn 2');
    expect(within(row('job-1')).getByText('Inspect parser')).toBeInTheDocument();
    // A run with no whole-turn summary says it has none, rather than showing a zero.
    expect(within(row('job-1')).getAllByText('Not collected')).toHaveLength(3);
    expect(within(row('job-1')).queryByText('0 B')).not.toBeInTheDocument();
    expect(within(row('job-1')).queryByText('0 CPU-s')).not.toBeInTheDocument();
    const filters = vi.mocked(getAdminRuns).mock.calls[0][0];
    expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86_400_000);
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Last 7 days');
    expect(screen.getByLabelText('Turn result')).toHaveTextContent('All results');
    expect(optionNames(screen.getByLabelText('Turn result'))).toEqual([
      'All results',
      'queued',
      'running',
      'succeeded',
      'failed',
      'cancelled',
    ]);
    const controls = within(screen.getByRole('group', { name: 'Filters' }));
    expect(controls.getAllByRole('combobox')).toHaveLength(2);
    expect(controls.getByRole('button', { name: 'Refresh' })).toBeInTheDocument();
    // The one text field searches for a user; nothing else is typed in.
    expect(controls.getAllByRole('textbox')).toEqual([
      controls.getByRole('textbox', { name: 'User' }),
    ]);
    expect(
      screen.queryByRole('button', { name: /More filters|Apply filters|Clear filters/ }),
    ).not.toBeInTheDocument();
    for (const label of ['User ID', 'Repository', 'Agent', 'Model', 'Host']) {
      expect(screen.queryByLabelText(label)).not.toBeInTheDocument();
    }
  });

  it('honours an absolute window and identities from a usage deep link', async () => {
    search.value =
      'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&model=model-a&user_id=owner-one';
    vi.mocked(getAdminRuns).mockResolvedValue(page());
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    // The link opens the turn level and reads nothing at the session level.
    expect(screen.getByRole('button', { name: 'Turns', pressed: true })).toBeInTheDocument();
    expect(getAdminConversations).not.toHaveBeenCalled();
    // The linked window replaces the seven-day default, and the identities the
    // usage row was grouped by travel with it.
    expect(vi.mocked(getAdminRuns).mock.calls[0][0]).toMatchObject({
      since: '2026-09-01T00:00:00.000Z',
      until: '2026-09-08T00:00:00.000Z',
      model: 'model-a',
      user_id: 'owner-one',
    });
    // The control names the window that is applied: a week that ended a month
    // ago is Custom, not "Last 7 days".
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Custom');
    // The user filter shows the user the link arrived with; no control shows
    // the model, so it is stated.
    const controls = within(screen.getByRole('group', { name: 'Filters' }));
    expect(controls.getByTitle('owner-one')).toHaveTextContent('owner-one');
    expect(screen.getByText('Model: model-a')).toBeInTheDocument();
  });

  it('keeps a linked window on Refresh instead of drifting with the clock', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-09-10T08:00:00Z'));
      search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z';
      vi.mocked(getAdminRuns).mockResolvedValue(page());
      render(<SessionsPage />);
      await screen.findByTitle('job-1');
      // The result row can render one effect before the child reports that
      // loading finished to the parent toolbar. Clicking during that gap is
      // correctly ignored because Refresh is still disabled.
      const refresh = screen.getByRole('button', { name: 'Refresh' });
      await waitFor(() => expect(refresh).toBeEnabled());
      vi.setSystemTime(new Date('2026-09-10T09:00:00Z'));
      fireEvent.click(refresh);
      await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
      expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({
        since: '2026-09-01T00:00:00.000Z',
        until: '2026-09-08T00:00:00.000Z',
      });
    } finally {
      vi.useRealTimers();
    }
  });

  it('refreshes a window that has aged past its preset', async () => {
    // The Created control reads Custom once the window is older than a preset
    // tolerance, so the refresh length has to come from the window on screen.
    // Reading it from the control's value produced an invalid date.
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-09-10T08:00:00Z'));
      vi.mocked(getAdminRuns).mockResolvedValue(page());
      render(<SessionsPage />);
      await screen.findByTitle('job-1');

      vi.setSystemTime(new Date('2026-09-10T08:06:00Z'));
      chooseOption(screen.getByLabelText('Turn result'), 'failed');
      await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
      expect(screen.getByLabelText('Turn created')).toHaveTextContent('Custom');

      const refresh = screen.getByRole('button', { name: 'Refresh' });
      await waitFor(() => expect(refresh).toBeEnabled());
      fireEvent.click(refresh);
      await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(3));
      const filters = vi.mocked(getAdminRuns).mock.lastCall![0];
      // The same seven-day window, re-anchored at the current time.
      expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86_400_000);
      expect(filters.until).toBe('2026-09-10T08:06:00.000Z');
      expect(filters.state).toBe('failed');
    } finally {
      vi.useRealTimers();
    }
  });

  it('follows a URL that changes while the list stays mounted', async () => {
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    expect(vi.mocked(getAdminRuns).mock.calls[0][0].model).toBeUndefined();

    search.set('since=2026-08-01T00:00:00.000Z&until=2026-08-08T00:00:00.000Z&model=model-a');
    await act(async () => {});
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.calls[1][0]).toMatchObject({
      since: '2026-08-01T00:00:00.000Z',
      until: '2026-08-08T00:00:00.000Z',
      model: 'model-a',
    });
  });

  it('reports an unusable link instead of answering for every run', async () => {
    // An inverted window is a broken link, not an empty selection. Falling back
    // to the default window would answer a question nobody asked.
    search.value = 'since=2026-09-08T00:00:00.000Z&until=2026-09-01T00:00:00.000Z';
    render(<SessionsPage />);
    await screen.findByRole('alert');
    expect(screen.getByText(/empty or inverted window/)).toBeInTheDocument();
    expect(getAdminRuns).not.toHaveBeenCalled();
  });

  it('reports a link naming a filter this list cannot express', async () => {
    search.value = 'since=2026-09-01T00:00:00.000Z&until=2026-09-08T00:00:00.000Z&foo=bar';
    render(<SessionsPage />);
    await screen.findByRole('alert');
    expect(screen.getByText(/Unsupported filter: foo/)).toBeInTheDocument();
    expect(getAdminRuns).not.toHaveBeenCalled();
  });

  it('keeps a one-day linked window when Status changes', async () => {
    // The Created control names the window that is applied, so changing a
    // non-time filter cannot re-derive seven days from a stale preset.
    search.value = 'since=2026-09-09T00:00:00.000Z&until=2026-09-10T00:00:00.000Z';
    vi.mocked(getAdminRuns).mockResolvedValue(page());
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    expect(screen.getByLabelText('Turn created')).toHaveTextContent('Custom');
    chooseOption(screen.getByLabelText('Turn result'), 'failed');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    expect(vi.mocked(getAdminRuns).mock.lastCall![0]).toMatchObject({
      since: '2026-09-09T00:00:00.000Z',
      until: '2026-09-10T00:00:00.000Z',
      state: 'failed',
    });
  });

  it('applies filters and paginates with the same window, filter scope and state badge', async () => {
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run({ state: 'queued' })], 'group-cursor'))
      .mockResolvedValueOnce(page([run({ id: 'job-2', title: 'Second run', state: 'queued' })]));
    chooseOption(screen.getByLabelText('Turn result'), 'queued');
    fireEvent.click(await screen.findByRole('button', { name: 'Load more turns' }));
    await screen.findByTitle('job-2');

    expect(vi.mocked(getAdminRuns).mock.calls[1][0]).toEqual(
      expect.objectContaining({ state: 'queued' }),
    );
    expect(getAdminRuns).toHaveBeenLastCalledWith(
      expect.objectContaining({
        state: 'queued',
        cursor: 'group-cursor',
        since: page().since,
        until: page().until,
      }),
      expect.any(AbortSignal),
    );
    expect(screen.getByTitle('job-1')).toBeInTheDocument();
    // Each turn names its own session, on its own row.
    expect(within(row('job-2')).getByText('Second run')).toBeInTheDocument();
    const table = within(screen.getByRole('table'));
    expect(table.getAllByText('queued')).toHaveLength(2);
  });

  it('applies Created and Status immediately and replaces previously paged rows', async () => {
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run()], 'cursor-2'))
      .mockResolvedValueOnce(page([run({ id: 'job-2' })]))
      .mockResolvedValueOnce(page([run({ id: 'job-30-days' })]))
      .mockResolvedValueOnce(page([run({ id: 'job-failed', state: 'failed' })]));
    render(<SessionsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Load more turns' }));
    await screen.findByTitle('job-2');

    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await screen.findByTitle('job-30-days');
    const timeFilters = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect(Date.parse(timeFilters.until!) - Date.parse(timeFilters.since!)).toBe(30 * 86_400_000);
    expect(timeFilters.cursor).toBeUndefined();
    expect(screen.queryByTitle('job-1')).not.toBeInTheDocument();
    expect(screen.queryByTitle('job-2')).not.toBeInTheDocument();

    chooseOption(screen.getByLabelText('Turn result'), 'failed');
    await screen.findByTitle('job-failed');
    const statusFilters = vi.mocked(getAdminRuns).mock.lastCall![0];
    expect(statusFilters.state).toBe('failed');
    expect(Date.parse(statusFilters.until!) - Date.parse(statusFilters.since!)).toBe(
      30 * 86_400_000,
    );
    expect(statusFilters.cursor).toBeUndefined();
    expect(screen.queryByTitle('job-30-days')).not.toBeInTheDocument();
    expect(getAdminRuns).toHaveBeenCalledTimes(4);
  });

  it('refreshes the time window while preserving Status and replacing previously paged rows', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date('2026-09-10T08:00:00Z'));
      vi.mocked(getAdminRuns)
        .mockResolvedValueOnce(page())
        .mockResolvedValueOnce(page([run({ state: 'failed' })], 'cursor-2'))
        .mockResolvedValueOnce(page([run({ id: 'job-2', state: 'failed' })]))
        .mockResolvedValueOnce(page([run({ id: 'refreshed-run', state: 'failed' })]));
      render(<SessionsPage />);
      await screen.findByTitle('job-1');
      chooseOption(screen.getByLabelText('Turn result'), 'failed');
      fireEvent.click(await screen.findByRole('button', { name: 'Load more turns' }));
      await screen.findByTitle('job-2');

      vi.setSystemTime(new Date('2026-09-10T09:00:00Z'));
      fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
      await screen.findByTitle('refreshed-run');
      const filters = vi.mocked(getAdminRuns).mock.lastCall![0];
      expect(filters.since).toBe('2026-09-03T09:00:00.000Z');
      expect(filters.until).toBe('2026-09-10T09:00:00.000Z');
      expect(filters.state).toBe('failed');
      expect(filters.cursor).toBeUndefined();
      expect(screen.getByLabelText('Turn result')).toHaveTextContent('failed');
      expect(screen.queryByTitle('job-1')).not.toBeInTheDocument();
      expect(screen.queryByTitle('job-2')).not.toBeInTheDocument();
      expect(getAdminRuns).toHaveBeenCalledTimes(4);
    } finally {
      vi.useRealTimers();
    }
  });

  it('ignores an old response when the filters change', async () => {
    const pending = deferred<AdminRunsPage>();
    vi.mocked(getAdminRuns)
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(page([run({ id: 'current-match' })]));
    render(<SessionsPage />);
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await screen.findByTitle('current-match');
    await act(async () => pending.resolve(page([run({ id: 'stale-match' })])));
    expect(screen.queryByTitle('stale-match')).not.toBeInTheDocument();
    expect(vi.mocked(getAdminRuns).mock.calls[0][1]?.aborted).toBe(true);
  });

  it('ignores a late pagination response after Status changes the filter scope', async () => {
    const pending = deferred<AdminRunsPage>();
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run()], 'old-cursor'))
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(page([run({ id: 'current-match', state: 'failed' })]));
    render(<SessionsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Load more turns' }));
    chooseOption(screen.getByLabelText('Turn result'), 'failed');
    await screen.findByTitle('current-match');
    expect(vi.mocked(getAdminRuns).mock.calls[1][1]?.aborted).toBe(true);
    expect(vi.mocked(getAdminRuns).mock.lastCall![0].cursor).toBeUndefined();

    await act(async () =>
      pending.resolve(page([run({ id: 'stale-match' })], 'another-old-cursor')),
    );
    expect(screen.queryByTitle('job-1')).not.toBeInTheDocument();
    expect(screen.queryByTitle('stale-match')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load more turns' })).not.toBeInTheDocument();
    expect(screen.getByTitle('current-match')).toBeInTheDocument();
  });

  it('clears retained cross-user rows when a later page rejects revoked access', async () => {
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run()], 'more'))
      .mockRejectedValueOnce(new APIError('FORBIDDEN', 'Admin permission revoked', 403));
    render(<SessionsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Load more turns' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByTitle('job-1')).not.toBeInTheDocument();
  });
});

describe('turn level resource cells', () => {
  it('shows a measured run\u2019s CPU and sampled memory peak, and never leaves them beside a new selection', async () => {
    vi.mocked(getAdminRuns)
      .mockResolvedValueOnce(page([run({ resource_summary: runSummary() })]))
      .mockResolvedValueOnce(page([run({ resource_summary: null })]));
    render(<SessionsPage />);
    await screen.findByTitle('job-1');
    expect(within(row('job-1')).getByText('80 CPU-s')).toBeInTheDocument();
    expect(
      within(row('job-1')).getByText(`${formatMemoryBytes(1_288_490_189)} \u00b7 sampled`),
    ).toBeInTheDocument();
    // An unsupported I/O metric does not make the row read as a zero.
    expect(screen.queryByText(/^0 B$/)).not.toBeInTheDocument();

    // A filter change replaces the page; the old numbers must go with it.
    chooseOption(screen.getByLabelText('Turn created'), 'Last 30 days');
    await waitFor(() => expect(getAdminRuns).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(within(row('job-1')).queryByText('80 CPU-s')).not.toBeInTheDocument(),
    );
    expect(within(row('job-1')).getAllByText('Not collected')).toHaveLength(3);
  });
});
