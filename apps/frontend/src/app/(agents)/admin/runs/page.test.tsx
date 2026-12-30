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

import type { AgentAccessApi } from '@/lib/api/session';
import type { AgentJobUsageApi } from '@/lib/api/agents';
import type {
  AdminAttemptTrajectory,
  AdminRun,
  AdminRunDetail,
  TurnResourceSummaryApi,
} from '@/lib/api/adminRuns';
import { APIError } from '@/lib/utils/errors';
import { inTimeZone } from '@/test/timeZone';

const auth = vi.hoisted(() => ({ access: undefined as AgentAccessApi | undefined, id: 'admin-1' }));
const route = vi.hoisted(() => ({ jobId: 'job-1' }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: auth.id, role: 'admin', agent_access: auth.access } } }),
}));
vi.mock('@/components/providers/AuthProvider', async () => {
  const actual = await vi.importActual<typeof import('@/components/providers/AuthProvider')>(
    '@/components/providers/AuthProvider',
  );
  return { ...actual };
});
vi.mock('next/navigation', () => ({
  useParams: () => route,
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/lib/api/adminRuns', () => ({
  getAdminRun: vi.fn(),
  getAdminAttemptTrajectory: vi.fn(),
}));
vi.mock('@/lib/api/adminConversations', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConversations')>()),
  getAdminConversation: vi.fn(),
}));
// The Startup fact has a client of its own.
vi.mock('@/lib/api/adminStartups', () => ({ getAdminStartups: vi.fn() }));

import { getAdminRun, getAdminAttemptTrajectory } from '@/lib/api/adminRuns';
import { getAdminConversation, type AdminConversationDetail } from '@/lib/api/adminConversations';
import { getAdminStartups, type AdminStartup } from '@/lib/api/adminStartups';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { getComputeServers } from '@/lib/api/compute';
import { serversNamed } from '@/test/compute';
import { deferred } from '@/test/deferred';
import { jobUsage } from '@/test/responses';
import { attemptTrajectory, observed, span } from '@/test/trajectories';
import { openAbout } from '../aboutTestFixtures';
import { startupOf, startupPage } from '../measurements/startups/startupTestFixtures';
import { dateTime } from '../shared';
import AdminRunPage from './[jobId]/page';

function run(overrides: Partial<AdminRun> = {}): AdminRun {
  return {
    id: 'job-1',
    title: 'Inspect parser',
    thread_id: 'thread-1',
    turn_no: 2,
    user_id: 'other-user',
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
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

function usage(): AgentJobUsageApi {
  return jobUsage({
    input_tokens: 20374,
    prompt_tokens: 40086,
    output_tokens: 413,
    cache_read_tokens: 19712,
  });
}

function detail(overrides: Partial<AdminRunDetail> = {}): AdminRunDetail {
  return {
    run: run(),
    attempts: [
      {
        attempt_id: 10,
        attempt_no: 1,
        host: 'host-a',
        physical_host: null,
        status: 'finished',
        started_at: '2026-09-10T08:00:00Z',
        finished_at: '2026-09-10T08:02:00Z',
      },
    ],
    usage: usage(),
    session_statistics: {
      model_seconds: 1667,
      tool_seconds: 6490,
      // Startup-inclusive; the page must never call this TTFT.
      first_output_seconds: 96,
      output_tokens_per_second: 257,
    },
    sandbox_id: null,
    failure: null,
    ...overrides,
  };
}

function attemptsDetail(): AdminRunDetail {
  return detail({
    attempts: [
      { ...detail().attempts[0], status: 'superseded' },
      {
        attempt_id: 20,
        attempt_no: 2,
        host: 'host-b',
        physical_host: null,
        status: 'finished',
        started_at: '2026-09-10T08:02:00Z',
        finished_at: '2026-09-10T08:03:00Z',
      },
    ],
  });
}

/** Two calls, the first with a process that is still at work, after the observer lost events. */
function trajectory(fields: Partial<AdminAttemptTrajectory> = {}): AdminAttemptTrajectory {
  return {
    ...attemptTrajectory(10, { duration_ms: 120_000 }),
    spans: [
      observed({ process_observer: 'ebpf-v1', process_events_lost: 2 }),
      span(1, 'tool', {
        name: 'Bash',
        clock: 'exact',
        duration_ms: 400,
        facts: {
          call_id: 'tool-1',
          cpu_usec: 200_000,
          mem_peak_bytes: 1024,
          io_write_bytes: 0,
          process_resources_partial: true,
        },
      }),
      span(2, 'tool', { name: 'Read', duration_ms: 500, facts: { call_id: 'tool-2' } }),
      span(3, 'process', { name: 'make', parent: 1, state: 'open', facts: { pid: 412 } }),
      span(4, 'process', { name: 'sh', facts: { pid: 415, exit_code: 0 } }),
    ],
    member_window: memberWindow(),
    ...fields,
  };
}

/** One attempt's whole-turn member execution window. */
function memberWindow(overrides: Partial<TurnResourceSummaryApi> = {}): TurnResourceSummaryApi {
  return {
    measurement_id: '00000000-0000-4000-8000-000000000001',
    state: 'final',
    source: 'kata-guest-member-window-v1',
    window: {
      duration_ms: 130_000,
      observed_through_ms: 130_000,
      open_scan_ms: 12,
      close_scan_ms: 15,
    },
    cpu: {
      status: 'available',
      method: 'live_and_exit_task_counters',
      usec: 80_000_000,
      capacity_cores: 2,
      reason_codes: [],
    },
    memory: {
      status: 'available',
      method: 'sampled_member_pss',
      peak_bytes: 1_288_490_189,
      sample_interval_ms: 1000,
      valid_samples: 131,
      expected_samples: 131,
      max_gap_ms: 1000,
      reason_codes: [],
    },
    storage_io: {
      status: 'unavailable',
      method: 'task_io_accounting',
      read_bytes: null,
      write_bytes: null,
      reason_codes: ['filesystem_attribution_unverified'],
    },
    ...overrides,
  };
}

/** A task of these turns, given newest first as the server does. */
function taskOf(ids: string[], total = ids.length, cursor: string | null = null) {
  return {
    conversation: { thread_id: 'thread-1', turn_count: total },
    turns: ids.map((id, at) => ({ id, turn_no: total - at })),
    next_cursor: cursor,
  } as unknown as AdminConversationDetail;
}

/** Why a turn waits, with nothing said of it yet. */
const WAITS = {
  host: null,
  physical_host: null,
  said_of: null,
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

beforeEach(() => {
  vi.clearAllMocks();
  // An assertion can fail before a queued response is consumed. Reset only
  // these API doubles so one test's one-shot response cannot reach the next.
  for (const read of [
    getAdminRun,
    getAdminAttemptTrajectory,
    getAdminConversation,
    getAdminStartups,
  ]) {
    vi.mocked(read).mockReset();
  }
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  auth.id = 'admin-1';
  route.jobId = 'job-1';
  vi.mocked(getAdminRun).mockResolvedValue(detail());
  vi.mocked(getAdminAttemptTrajectory).mockResolvedValue(trajectory());
  vi.mocked(getAdminConversation).mockResolvedValue(taskOf(['job-1']));
  // A turn from before startups were recorded has none.
  vi.mocked(getAdminStartups).mockResolvedValue(startupPage({ startups: [] }));
});
afterEach(cleanup);

// The page says local times, with the zone named; these tests view it from New York.
inTimeZone('America/New_York');

const startupFact = () =>
  screen.getByText('Startup', { selector: 'dt' }).nextElementSibling as HTMLElement;

describe('admin run observation', () => {
  it('shows how long the turn took to start, linked to the stages', async () => {
    const own = { attempt_id: 10, job_id: 'job-1' };
    vi.mocked(getAdminStartups).mockResolvedValue(
      startupPage({ startups: [startupOf(10, { ...own, duration_ms: 3_731 })] }),
    );
    render(<AdminRunPage />);
    const link = await screen.findByRole('link', { name: '3.73 s' });
    expect(link).toHaveAttribute('href', '/admin/measurements?turn=job-1&startup=10');
    // One that ended well needs no word beside its duration, and the only one no number.
    expect(startupFact()).toHaveTextContent(/^3\.73 s$/);
  });

  it('shows the startup of every run from one read', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(attemptsDetail());
    const startup = (attempt_id: number, over: Partial<AdminStartup>) =>
      startupOf(attempt_id, { job_id: 'job-1', ...over });
    vi.mocked(getAdminStartups).mockResolvedValue(
      startupPage({
        startups: [
          startup(20, { attempt_no: 2, duration_ms: 412 }),
          startup(10, { state: 'lost', duration_ms: null }),
        ],
      }),
    );
    render(<AdminRunPage />);
    await screen.findByRole('link', { name: '412 ms' });
    expect(startupFact().textContent).toBe('Run 1StagesCut offRun 2412 ms');
    expect(
      within(startupFact())
        .getAllByRole('link')
        .map((link) => link.getAttribute('href')),
    ).toEqual([
      '/admin/measurements?turn=job-1&startup=10',
      '/admin/measurements?turn=job-1&startup=20',
    ]);
    expect(getAdminStartups).toHaveBeenCalledTimes(1);
    expect(vi.mocked(getAdminStartups).mock.calls[0][0]).toMatchObject({ job_id: 'job-1' });
  });

  it('keeps the startup’s line while it is read, and says what it could not read', async () => {
    const answer = deferred<Awaited<ReturnType<typeof getAdminStartups>>>();
    vi.mocked(getAdminStartups).mockReturnValue(answer.promise);
    render(<AdminRunPage />);
    await screen.findByText('Startup', { selector: 'dt' });
    expect(startupFact()).toHaveTextContent('');
    await act(async () => answer.reject(new APIError('INTERNAL', 'No startups today', 500)));
    expect(startupFact()).toHaveTextContent('Unavailable');
    expect(within(startupFact()).getByText('Unavailable')).toHaveAttribute(
      'title',
      'No startups today',
    );
  });

  describe('of a turn that is not over', () => {
    const own = { attempt_id: 10, job_id: 'job-1' };
    const ended = () => startupPage({ startups: [startupOf(10, { ...own, duration_ms: 3_731 })] });
    const underWay = () =>
      startupPage({ startups: [startupOf(10, { ...own, state: 'open', duration_ms: null })] });
    const seconds = (count: number) => act(async () => vi.advanceTimersByTimeAsync(count * 1_000));
    /** Shows a turn whose latest run began so many seconds ago. */
    async function show(ago: number, status = 'running') {
      const started_at = new Date(Date.now() - ago * 1_000).toISOString();
      const attempts = [{ ...detail().attempts[0], status, started_at, finished_at: null }];
      vi.mocked(getAdminRun).mockResolvedValue(
        detail({ run: run({ state: 'running' }), attempts }),
      );
      render(<AdminRunPage />);
      await waitFor(() => expect(startupFact()).toHaveTextContent(/./));
    }
    beforeEach(() => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
    });
    afterEach(() => {
      vi.useRealTimers();
    });

    it('reads the startup again until it is there', async () => {
      await show(5);
      expect(startupFact()).toHaveTextContent(/^Not recorded yet$/);
      vi.mocked(getAdminStartups).mockResolvedValue(underWay());
      await seconds(5);
      expect(startupFact()).toHaveTextContent('Under way');
      vi.mocked(getAdminStartups).mockResolvedValue(ended());
      await seconds(5);
      expect(startupFact()).toHaveTextContent('3.73 s');
      const asked = vi.mocked(getAdminStartups).mock.calls.length;
      await seconds(20);
      expect(getAdminStartups).toHaveBeenCalledTimes(asked);
    });

    it('waits a few minutes for a startup that never comes, and no longer', async () => {
      await show(270);
      vi.mocked(getAdminStartups).mockRejectedValue(new APIError('INTERNAL', 'Away', 500));
      await seconds(20);
      expect(startupFact()).toHaveTextContent(/^Not recorded yet$/);
      await seconds(20);
      expect(startupFact()).toHaveTextContent(/^Not recorded$/);
      const asked = vi.mocked(getAdminStartups).mock.calls.length;
      expect(asked).toBeGreaterThan(4);
      await seconds(60);
      expect(getAdminStartups).toHaveBeenCalledTimes(asked);
    });

    it('waits for none of a run that is over', async () => {
      await show(5, 'superseded');
      expect(startupFact()).toHaveTextContent(/^Not recorded$/);
      await seconds(20);
      expect(getAdminStartups).toHaveBeenCalledTimes(1);
    });

    it('goes on reading one that takes longer than that', async () => {
      vi.mocked(getAdminStartups).mockResolvedValue(underWay());
      await show(1_800);
      expect(startupFact()).toHaveTextContent('Under way');
      vi.mocked(getAdminStartups).mockResolvedValue(ended());
      await seconds(5);
      expect(startupFact()).toHaveTextContent('3.73 s');
    });
  });

  it('shows where and when a single-run turn ran, its resource summary and tool-call evidence, and that no startup was recorded', async () => {
    render(<AdminRunPage />);
    const facts = (await screen.findByText('Server', { selector: 'dt' })).closest('dl')!;
    const value = (label: string) =>
      within(facts).getByText(label, { selector: 'dt' }).nextElementSibling;
    expect(value('Server')).toHaveTextContent('host-a');
    expect(value('Started')).toHaveTextContent('Sep 10, 2026, 4:00:00 AM EDT');
    expect(value('Finished')).toHaveTextContent('Sep 10, 2026, 4:02:00 AM EDT');
    expect(within(value('Started') as HTMLElement).getByText(/EDT$/)).toHaveAttribute(
      'title',
      expect.stringMatching(/\nSep 10, 2026, 8:00:00\sAM UTC$/),
    );
    // The facts print UTC as text too, for those who cannot hover.
    expect(value('Started')).toHaveTextContent('Sep 10, 2026, 8:00:00 AM UTC');
    expect(value('Finished')).toHaveTextContent('Sep 10, 2026, 8:02:00 AM UTC');
    // The turn names its session as the admin list does.
    expect(value('Task')).toHaveTextContent('thread-1');
    // A turn that ran once has no runs to tell apart.
    expect(screen.queryByText(/attempt/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Restarted/)).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();

    // Timing provenance and incomplete process evidence are exposed.
    await screen.findByText('Exact · hooks');
    expect(screen.getByText('Approximate · messages')).toBeInTheDocument();
    expect(screen.getByText('200ms')).toBeInTheDocument();
    expect(screen.getByText('0 B')).toBeInTheDocument();
    expect(screen.getByText(/not observed · 2 events lost; values may be/)).toBeInTheDocument();
    expect(screen.getByText('Call 1 · Incomplete')).toBeInTheDocument();
    expect(screen.getByText('Call 2')).toBeInTheDocument();
    expect(openAbout('Tool calls')).toHaveTextContent(/peak of its largest single process/);

    // A concise resource summary with independent missing values.
    const panel = await screen.findByRole('region', { name: 'Agent and tools' });
    expect(within(panel).getByText('CPU usage (avg)').parentElement).toHaveTextContent('30.8%');
    expect(within(panel).getByText('Peak memory (sampled)').parentElement).toHaveTextContent(
      '1.2 GiB',
    );
    expect(within(panel).getByText('Storage read').parentElement).toHaveTextContent('Unavailable');
    expect(within(panel).getByText('Storage write').parentElement).toHaveTextContent('Unavailable');
    expect(within(panel).getByText('Storage read').nextElementSibling).toHaveAttribute(
      'title',
      expect.stringContaining('do not prove which filesystem this I/O reached'),
    );
    expect(screen.queryByText('Turn resource summary')).not.toBeInTheDocument();
    expect(screen.queryByText('Method and reasons')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Refresh resources' })).not.toBeInTheDocument();

    await waitFor(() => expect(startupFact()).toHaveTextContent(/^Not recorded$/));
  });

  it('lists the processes with the calls they started during and how they exited', async () => {
    render(<AdminRunPage />);
    fireEvent.click(await screen.findByText('2 recorded'));
    const table = within(screen.getByRole('region', { name: 'Processes table' }));
    const cells = (name: string) =>
      within(table.getByRole('rowheader', { name }).closest('tr')!)
        .getAllByRole('cell')
        .map((cell) => cell.textContent);
    const unmeasured = ['Unavailable', 'Unavailable', 'Unavailable / Unavailable'];
    expect(cells('make')).toEqual(['412', '1', ...unmeasured, 'Not observed']);
    expect(cells('sh')).toEqual(['415', 'Unattributed', ...unmeasured, '0']);
  });

  it('says what was not measured of a turn', async () => {
    vi.mocked(getAdminAttemptTrajectory).mockResolvedValue(
      trajectory({ spans: [], member_window: null }),
    );
    render(<AdminRunPage />);
    expect(await screen.findByText('Nothing was measured for this turn.')).toBeVisible();
    cleanup();

    vi.mocked(getAdminAttemptTrajectory).mockResolvedValue(
      trajectory({ spans: [span(1, 'tool')], member_window: null }),
    );
    render(<AdminRunPage />);
    expect(
      await screen.findByText('No resource measurements were recorded for this turn.'),
    ).toBeVisible();
    expect(screen.getByText('Process observation unavailable')).toBeVisible();
    expect(screen.getByText('Call 1')).toBeVisible();
  });

  it('reads the latest run, including one that starts after a refresh', async () => {
    const initial = attemptsDetail();
    const newest = {
      ...initial.attempts[1],
      attempt_id: 30,
      attempt_no: 3,
      host: 'host-c',
      status: 'running',
      started_at: '2026-09-10T08:04:00Z',
      finished_at: null,
    };
    // Runs arrive in any order; the latest is the highest run number.
    vi.mocked(getAdminRun)
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce(
        detail({
          run: run({ state: 'running' }),
          attempts: [initial.attempts[0], newest, { ...initial.attempts[1], status: 'superseded' }],
        }),
      );
    render(<AdminRunPage />);
    await screen.findByText('host-b');
    await waitFor(() =>
      expect(getAdminAttemptTrajectory).toHaveBeenLastCalledWith(
        'job-1',
        20,
        expect.any(AbortSignal),
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh turn' }));
    await screen.findByText('host-c');
    await waitFor(() =>
      expect(getAdminAttemptTrajectory).toHaveBeenLastCalledWith(
        'job-1',
        30,
        expect.any(AbortSignal),
      ),
    );
    // Still running, so the turn has no end time yet.
    expect(screen.queryByText('Finished', { selector: 'dt' })).not.toBeInTheDocument();
    expect(
      screen.getByText(/^Restarted 2 times: the run on host-a stopped responding/),
    ).toBeVisible();
  });

  it('says of each earlier run where it was, how it ended and when, the first one first', async () => {
    const [first, second] = attemptsDetail().attempts;
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({
        attempts: [
          { ...second, attempt_id: 30, attempt_no: 3, host: 'host-c' },
          { ...second, status: 'aborted' },
          first,
        ],
      }),
    );
    render(<AdminRunPage />);
    const ended = (at: string | null) => dateTime(at);
    expect(await screen.findByText(/^Restarted/)).toHaveTextContent(
      `Restarted 2 times: the run on host-a stopped responding (${ended(first.finished_at)}); ` +
        `the run on host-b could not start (${ended(second.finished_at)}).`,
    );
  });

  it('heads a turn with its number, its task’s title as the way back, and gives its ID once', async () => {
    render(<AdminRunPage />);
    // Until the turn is read, the page is named for what it is.
    expect(screen.getByRole('heading', { level: 1, name: 'Turn' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { level: 1, name: 'Turn 2' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Inspect parser' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/admin\/sessions\/thread-1/),
    );
    // The way back has one line for it; under the heading it is whole.
    expect(screen.getByText('Inspect parser', { selector: 'p' })).toBeInTheDocument();
    expect(screen.getAllByText('job-1')).toHaveLength(1);
    expect(screen.getByRole('button', { name: 'Copy turn ID' })).toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminRun).mockResolvedValue(detail({ run: run({ title: null }) }));
    render(<AdminRunPage />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Turn 2' })).toBeInTheDocument();
    expect(screen.getAllByText('job-1')).toHaveLength(1);
  });

  it('explains a queued turn without assuming why it has not started', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({ run: run({ state: 'queued' }), attempts: [] }),
    );
    render(<AdminRunPage />);
    expect(await screen.findByText('Waiting to start')).toBeInTheDocument();
    expect(screen.getByText('Waiting')).toBeInTheDocument();
    expect(screen.queryByText('Server', { selector: 'dt' })).not.toBeInTheDocument();
    expect(screen.queryByText('Started', { selector: 'dt' })).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Why it waits' })).not.toBeInTheDocument();
  });

  it('says once that a turn waits for its owner’s others, with their name', async () => {
    const names = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValueOnce(names.promise);
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({
        run: run({ state: 'queued', user_id: 'user-waits' }),
        attempts: [],
        wait: { ...WAITS, cause: 'account_limit', running_turns: 2, turn_limit: 2 },
      }),
    );
    render(<AdminRunPage />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalledWith(['user-waits']));
    expect(screen.queryByRole('group', { name: 'Why it waits' })).not.toBeInTheDocument();

    const ada: Partial<AccountEntry> = { id: 'user-waits', email: 'ada@example.edu' };
    names.resolve({ accounts: [ada as AccountEntry] });
    expect(await screen.findByRole('group', { name: 'Why it waits' })).toHaveTextContent(
      'ada@example.edu is running 2 turns',
    );
  });

  it('says why a turn waits in the place of a failure, and only that it waits when nobody knows', async () => {
    const waits = (wait: AdminRunDetail['wait']) =>
      detail({ run: run({ state: 'queued' }), attempts: [], wait });
    const wait: AdminRunDetail['wait'] = {
      ...WAITS,
      cause: 'server_offline',
      said_of: 'only',
      host: 'runner-a',
      physical_host: 'oak',
    };
    vi.mocked(getAdminRun).mockResolvedValue(waits(wait));
    render(<AdminRunPage />);
    expect(await screen.findByRole('group', { name: 'Why it waits' })).toHaveTextContent(
      'Only oak can run this turn, and it is offline.',
    );
    expect(screen.getByText('Waiting')).toBeInTheDocument();
    expect(screen.queryByText('Waiting to start')).not.toBeInTheDocument();
    cleanup();

    vi.mocked(getAdminRun).mockResolvedValue(waits({ ...wait, cause: 'unknown', host: null }));
    route.jobId = 'job-9';
    render(<AdminRunPage />);
    expect(await screen.findByText('Waiting')).toBeInTheDocument();
    expect(screen.queryByText('Waiting to start')).not.toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Why it waits' })).not.toBeInTheDocument();
  });

  it.each([
    ['personal', 'Billed by the owner’s provider'],
    ['provided', 'Billed by this deployment’s provider'],
  ] as const)(
    'says who bills a turn on a %s connection, with no cost figure',
    async (source, by) => {
      vi.mocked(getAdminRun).mockResolvedValue(detail({ usage: { ...usage(), source } }));

      render(<AdminRunPage />);
      const tokens = within(await screen.findByRole('region', { name: 'Tokens' }));
      expect(tokens.getByText('Cost').nextElementSibling).toHaveTextContent(by);
    },
  );

  it('says nothing of the cost of a turn that named no connection', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(detail({ usage: usage() }));

    render(<AdminRunPage />);
    const tokens = within(await screen.findByRole('region', { name: 'Tokens' }));
    expect(tokens.getByText('Input')).toBeInTheDocument();
    expect(tokens.queryByText('Cost')).not.toBeInTheDocument();
  });

  it('removes retained metadata when a run refresh receives 403', async () => {
    render(<AdminRunPage />);
    await screen.findByRole('link', { name: 'Inspect parser' });
    vi.mocked(getAdminRun).mockRejectedValueOnce(
      new APIError('FORBIDDEN', 'Admin permission revoked', 403),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh turn' }));
    await screen.findByText('Admin access required');
    expect(auth.access?.permissions).toContain('agent.admin');
    expect(screen.queryByText('Inspect parser')).not.toBeInTheDocument();
    expect(screen.queryByText('$0.00978569')).not.toBeInTheDocument();
  });

  it('allows a failed resource read to retry and revokes access if that read receives 403', async () => {
    vi.mocked(getAdminAttemptTrajectory).mockRejectedValueOnce(new Error('Resource read failed'));
    render(<AdminRunPage />);
    await screen.findByRole('link', { name: 'Inspect parser' });
    await screen.findByText('Resource read failed');
    vi.mocked(getAdminAttemptTrajectory).mockRejectedValueOnce(
      new APIError('FORBIDDEN', 'Admin permission revoked', 403),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('Inspect parser')).not.toBeInTheDocument();
    expect(screen.queryByText('$0.00978569')).not.toBeInTheDocument();
  });

  it('says in one line that a turn restarted and keeps its summaries whole', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(attemptsDetail());
    const pending = deferred<Awaited<ReturnType<typeof getAdminAttemptTrajectory>>>();
    vi.mocked(getAdminAttemptTrajectory).mockReturnValueOnce(pending.promise);
    render(<AdminRunPage />);
    await screen.findByText('host-b');
    const note = screen.getByText(
      'Restarted once: the run on host-a stopped responding (Sep 10, 2026, 4:02:00 AM EDT).',
    );
    expect(note).toBeVisible();
    // Which sections cover which runs is on hover, not another paragraph.
    expect(note).toHaveAttribute(
      'title',
      'Tool calls and their resources show the latest run; the other figures and tokens cover every run.',
    );
    expect(screen.queryByRole('button', { name: /Previous attempts/ })).not.toBeInTheDocument();
    // Both summary sections describe the entire turn, every run included.
    expect(getAdminRun).toHaveBeenCalledTimes(1);
    expect(screen.getByText('27m 47s')).toBeVisible();
    expect(screen.getByText('257')).toBeVisible();
    expect(
      within(screen.getByRole('region', { name: 'Tokens' })).getByText('Input').nextElementSibling,
    ).toHaveTextContent('20,374');
    await waitFor(() => expect(getAdminAttemptTrajectory).toHaveBeenCalled());
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('does not blame the model provider when the agent’s own server failed', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({
        run: run({ state: 'failed' }),
        failure: { reason: 'agent_server_failed', exit_code: null },
      }),
    );
    render(<AdminRunPage />);
    const failure = within(await screen.findByRole('group', { name: 'Why it failed' }));
    expect(
      failure.getByText(
        'The agent’s own server process stopped answering or failed during the turn.',
      ),
    ).toBeVisible();
    expect(failure.queryByText(/model provider/)).not.toBeInTheDocument();
  });

  it('says why a failed turn failed, in one line per empty summary and without its message', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({
        run: run({ state: 'failed' }),
        failure: { reason: 'agent_exited', exit_code: 137 },
        session_statistics: null,
        usage: jobUsage(),
      }),
    );
    render(<AdminRunPage />);
    const failure = within(await screen.findByRole('group', { name: 'Why it failed' }));
    expect(
      failure.getByText(
        'The agent exited before it finished the turn. It exited with code 137: the system killed it, often for running out of memory.',
      ),
    ).toBeVisible();
    fireEvent.click(failure.getByRole('button', { name: 'About the failure' }));
    expect(screen.getByRole('dialog', { name: 'About the failure' })).toHaveTextContent(
      'The failure message and the agent’s last output are not shown here',
    );
    // Nothing measured reads as one line each, not a column of gaps.
    expect(
      screen.getByText('The turn recorded no agent activity to estimate its other figures from.'),
    ).toBeVisible();
    expect(screen.queryByText('Model time')).not.toBeInTheDocument();
    const tokens = within(screen.getByRole('region', { name: 'Tokens' }));
    expect(tokens.getByText('The agent reported no token usage for this turn.')).toBeVisible();
    expect(tokens.queryByText('Input')).not.toBeInTheDocument();
  });

  it('has no failure section for a turn that did not fail', async () => {
    render(<AdminRunPage />);
    await screen.findByRole('link', { name: 'Inspect parser' });
    expect(screen.queryByRole('group', { name: 'Why it failed' })).not.toBeInTheDocument();
  });

  it('names the servers of its runs, and the one that it waits for, by the names they were given', async () => {
    vi.mocked(getComputeServers).mockResolvedValue(
      serversNamed({ 'host-a': 'oak', 'host-b': 'elm' }),
    );
    onTestFinished(() => void vi.mocked(getComputeServers).mockReset());
    vi.mocked(getAdminRun).mockResolvedValue(attemptsDetail());
    render(<AdminRunPage />);
    const server = await screen.findByRole('link', { name: 'elm' });
    expect(server).toHaveAttribute('title', 'elm · host ID host-b');
    expect(server).toHaveAttribute('href', '/admin/servers/host-b');
    expect(screen.getByText(/^Restarted once: the run on oak stopped responding/)).toBeVisible();
    cleanup();

    const wait: AdminRunDetail['wait'] = {
      ...WAITS,
      cause: 'server_offline',
      said_of: 'only',
      host: 'host-a',
      physical_host: 'machine',
    };
    route.jobId = 'job-9';
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({ run: run({ state: 'queued' }), attempts: [], wait }),
    );
    render(<AdminRunPage />);
    expect(await screen.findByRole('group', { name: 'Why it waits' })).toHaveTextContent(
      'Only oak can run this turn',
    );
  });

  it('links the user, server and sandbox, naming the server as the Servers page does', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({
        sandbox_id: 'sandbox-1',
        attempts: [
          {
            ...detail().attempts[0],
            status: 'superseded',
            host: 'runner-host-a',
            physical_host: 'rack-a-03',
          },
          {
            attempt_id: 20,
            attempt_no: 2,
            host: 'runner-host-b',
            physical_host: 'rack-b-01',
            status: 'finished',
            started_at: '2026-09-10T08:02:00Z',
            finished_at: '2026-09-10T08:03:00Z',
          },
        ],
      }),
    );
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: 'other-user', email: 'other@example.edu' } as AccountEntry],
    });
    render(<AdminRunPage />);
    const server = await screen.findByRole('link', { name: 'rack-b-01' });
    expect(server).toHaveAttribute('href', '/admin/servers/runner-host-b');
    // The host ID is what the name stands for; it stays on hover.
    expect(server).toHaveAttribute('title', 'rack-b-01 · host ID runner-host-b');
    expect(screen.queryByText('runner-host-b')).not.toBeInTheDocument();
    // The user is named as People names them and opens their account page.
    expect(await screen.findByRole('link', { name: 'other@example.edu' })).toHaveAttribute(
      'href',
      '/admin/users/other-user',
    );
    expect(screen.getByRole('link', { name: 'sandbox-1' })).toHaveAttribute(
      'href',
      '/admin/sandboxes/sandbox-1',
    );
    expect(screen.getByRole('link', { name: 'thread-1' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/admin\/sessions\/thread-1/),
    );
    expect(
      screen.getByText(/^Restarted once: the run on rack-a-03 stopped responding/),
    ).toBeVisible();
  });

  it('shows nothing of a turn after navigating to another, whose reads it sends', async () => {
    vi.mocked(getAdminRun).mockResolvedValueOnce(attemptsDetail());
    const pending = deferred<Awaited<ReturnType<typeof getAdminAttemptTrajectory>>>();
    vi.mocked(getAdminAttemptTrajectory).mockReturnValueOnce(pending.promise);
    const view = render(<AdminRunPage />);
    await screen.findByText('host-b');
    await waitFor(() => expect(getAdminAttemptTrajectory).toHaveBeenCalled());

    route.jobId = 'job-2';
    vi.mocked(getAdminRun).mockResolvedValueOnce(
      detail({
        run: run({ id: 'job-2', title: 'Second run' }),
        attempts: [{ ...detail().attempts[0], attempt_id: 40, host: 'host-d' }],
      }),
    );
    view.rerender(<AdminRunPage />);
    await screen.findByText('host-d');
    expect(screen.queryByText('host-b')).not.toBeInTheDocument();
    expect(screen.queryByText(/Restarted/)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(getAdminAttemptTrajectory).toHaveBeenLastCalledWith(
        'job-2',
        40,
        expect.any(AbortSignal),
      ),
    );
  });

  it('says which turn of the task it is, and steps to the ones beside it', async () => {
    vi.mocked(getAdminConversation).mockResolvedValue(taskOf(['job-3', 'job-1', 'job-0']));
    render(<AdminRunPage />);
    const steps = within(await screen.findByRole('navigation', { name: 'Turns of this task' }));
    expect(steps.getByText('2 of 3')).toBeVisible();
    expect(steps.getByRole('link', { name: 'Previous turn' })).toHaveAttribute(
      'href',
      '/admin/runs/job-0',
    );
    expect(steps.getByRole('link', { name: 'Next turn' })).toHaveAttribute(
      'href',
      '/admin/runs/job-3',
    );
    cleanup();
    // The newest one has none after it, and a task of one turn has no steps at all.
    vi.mocked(getAdminConversation).mockResolvedValue(taskOf(['job-1', 'job-0']));
    render(<AdminRunPage />);
    await screen.findByText('2 of 2');
    expect(screen.queryByRole('link', { name: 'Next turn' })).not.toBeInTheDocument();
    cleanup();
    vi.mocked(getAdminConversation).mockResolvedValue(taskOf(['job-1']));
    render(<AdminRunPage />);
    await screen.findByText('host-a');
    await waitFor(() => expect(screen.queryByText('1 of 1')).not.toBeInTheDocument());
  });

  it('finds the place of a turn past the first page of its task', async () => {
    vi.mocked(getAdminConversation).mockImplementation(async (_, params) =>
      params?.limit
        ? taskOf(['job-3', 'job-2', 'job-1', 'job-0'], 60)
        : taskOf(['job-3', 'job-2'], 60, 'older'),
    );
    render(<AdminRunPage />);
    expect(await screen.findByText('58 of 60')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Previous turn' })).toHaveAttribute(
      'href',
      '/admin/runs/job-0',
    );
  });

  it('counts by the last answer of the task, not by an older one with more turns', async () => {
    const ids = (from: number, to: number) =>
      Array.from({ length: from - to + 1 }, (_, at) => `job-${from - at}`);
    let newest = 60;
    vi.mocked(getAdminConversation).mockImplementation(async (_, params) =>
      params?.limit
        ? taskOf(ids(newest, 1), newest)
        : taskOf(ids(newest, newest - 49), newest, 'older'),
    );
    const open = (jobId: string) => {
      cleanup();
      route.jobId = jobId;
      vi.mocked(getAdminRun).mockResolvedValue(detail({ run: run({ id: jobId }) }));
      render(<AdminRunPage />);
    };
    open('job-5');
    expect(await screen.findByText('5 of 60')).toBeVisible();
    newest = 62;
    open('job-60');
    expect(await screen.findByText('60 of 62')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Next turn' })).toHaveAttribute(
      'href',
      '/admin/runs/job-61',
    );
    newest = 63;
    fireEvent.click(screen.getByRole('button', { name: 'Refresh turn' }));
    expect(await screen.findByText('60 of 63')).toBeVisible();
  });

  it('has no steps where the turns before it are not in the answer', async () => {
    const ids = Array.from({ length: 200 }, (_, at) => `job-${250 - at}`);
    vi.mocked(getAdminConversation).mockImplementation(async (_, params) =>
      taskOf(ids.slice(0, params?.limit ?? 50), 250, 'older'),
    );
    route.jobId = 'job-51';
    render(<AdminRunPage />);
    await screen.findByText('host-a');
    await waitFor(() => expect(getAdminConversation).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(screen.queryByRole('navigation', { name: 'Turns of this task' })).toBeNull();
    cleanup();
    route.jobId = 'job-52';
    render(<AdminRunPage />);
    expect(await screen.findByText('52 of 250')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Previous turn' })).toHaveAttribute(
      'href',
      '/admin/runs/job-51',
    );
  });

  it('follows a turn until it ends, but not in a hidden tab', async () => {
    vi.useFakeTimers();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
    const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    try {
      const running = attemptsDetail();
      running.run.state = 'running';
      vi.mocked(getAdminRun).mockResolvedValue(running);
      render(<AdminRunPage />);
      await pass(0);
      expect(screen.getByText('So far')).toBeInTheDocument();
      expect(getAdminRun).toHaveBeenCalledTimes(1);
      await pass(5_000);
      expect(getAdminRun).toHaveBeenCalledTimes(2);

      hidden.mockReturnValue(true);
      act(() => void document.dispatchEvent(new Event('visibilitychange')));
      await pass(60_000);
      expect(getAdminRun).toHaveBeenCalledTimes(2);

      const resources = vi.mocked(getAdminAttemptTrajectory).mock.calls.length;
      vi.mocked(getAdminRun).mockResolvedValue(attemptsDetail());
      hidden.mockReturnValue(false);
      act(() => void document.dispatchEvent(new Event('visibilitychange')));
      await pass(0);
      expect(screen.queryByText('So far')).not.toBeInTheDocument();
      expect(screen.getByText('With startup')).toBeInTheDocument();
      // What it used is read once more, with its end.
      expect(getAdminAttemptTrajectory).toHaveBeenCalledTimes(resources + 1);
      const asked = vi.mocked(getAdminRun).mock.calls.length;
      await pass(60_000);
      expect(getAdminRun).toHaveBeenCalledTimes(asked);
    } finally {
      hidden.mockRestore();
      vi.useRealTimers();
    }
  });

  it('says so when a running turn can no longer be read', async () => {
    vi.useFakeTimers();
    try {
      const running = attemptsDetail();
      running.run.state = 'running';
      vi.mocked(getAdminRun).mockResolvedValueOnce(running).mockRejectedValue(new Error('Offline'));
      render(<AdminRunPage />);
      await act(() => vi.advanceTimersByTimeAsync(0));
      await act(() => vi.advanceTimersByTimeAsync(5_000));
      expect(screen.getByText(/Offline/)).toBeInTheDocument();
      expect(screen.getByText('So far')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
