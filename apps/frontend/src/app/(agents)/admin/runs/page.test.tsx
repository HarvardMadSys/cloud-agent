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

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentAccessApi } from '@/lib/api/session';
import type {
  AgentAttemptTelemetryApi,
  AgentJobUsageApi,
  AttemptResourcesApi,
} from '@/lib/api/agents';
import type { AdminRun, AdminRunDetail, TurnResourceSummaryApi } from '@/lib/api/adminRuns';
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
  getAdminAttemptResources: vi.fn(),
}));
// The Startup line reads the measurement surface, a different client. Mocked
// for the same reason the run client is: jsdom has no control plane to answer,
// and a real fetch would fail these tests for a reason unrelated to what they
// assert.
const measurements = vi.hoisted(() => ({
  listMeasurements: vi.fn(),
  getMeasurement: vi.fn(),
}));
vi.mock('@/lib/api/adminMeasurements', () => ({
  listMeasurements: measurements.listMeasurements,
  getMeasurement: measurements.getMeasurement,
}));

import { getAdminRun, getAdminAttemptResources } from '@/lib/api/adminRuns';
import { listMeasurements } from '@/lib/api/adminMeasurements';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AccountEntry } from '@/lib/api/accounts';
import { deferred } from '@/test/deferred';
import AdminRunPage from './[jobId]/page';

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

function usage(): AgentJobUsageApi {
  return {
    runtime: {
      input_tokens: 20374,
      normalized_input_tokens: 40086,
      output_tokens: 413,
      cache_read_tokens: 19712,
    },
  };
}

function detail(overrides: Partial<AdminRunDetail> = {}): AdminRunDetail {
  return {
    run: run(),
    attempts: [
      {
        attempt_id: 10,
        attempt_no: 1,
        host: 'host-a',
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
      timing_source: 'message_events',
    },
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
        status: 'finished',
        started_at: '2026-09-10T08:02:00Z',
        finished_at: '2026-09-10T08:03:00Z',
      },
    ],
  });
}

/**
 * The real response shape: the turn summary is one of the attempt's resources,
 * not a sibling of them. Overrides replace entries inside `resources`, so a
 * case cannot accidentally exercise a shape the server never sends.
 */
function resources(override: Partial<AttemptResourcesApi> = {}): AgentAttemptTelemetryApi {
  return {
    attempt_id: 10,
    attempt_no: 1,
    continuity_mode: 'hot',
    context_status: 'live',
    duration_ms: 120000,
    resources: {
      turn_summary: turnSummary(),
      ...override,
      // Deliberately stale numeric values with coverage zero: these must not
      // become whole-sandbox readings merely because the fields are populated.
      cpu_usec: 999000000,
      mem_peak_bytes: 999000000,
      mem_avg_bytes: null,
      io_read_bytes: 0,
      io_write_bytes: 0,
      net_rx_bytes: null,
      net_tx_bytes: null,
      sample_count: 0,
      coverage: 0,
      sampler_version: 'shared-member-v1',
      process_observer: 'ebpf-v1',
      process_observation_complete: false,
      process_events_lost: 2,
      tool_calls: [
        {
          call_seq: 1,
          tool_use_id: 'tool-1',
          tool_name: 'Bash',
          timing_source: 'exact',
          duration_ms: 400,
          sample_count: 0,
          overlap_n: 1,
          measured_span_ms: null,
          cpu_usec_exclusive: null,
          cpu_usec_shared: null,
          mem_peak_exclusive_bytes: null,
          mem_peak_shared_bytes: null,
          process_cpu_usec: 200000,
          process_mem_peak_bytes: 1024,
          process_io_read_bytes: null,
          process_io_write_bytes: 0,
          process_resources_partial: true,
        },
        {
          call_seq: 2,
          tool_use_id: 'tool-2',
          tool_name: 'Read',
          timing_source: 'message',
          duration_ms: 500,
          sample_count: 0,
          overlap_n: 1,
          measured_span_ms: null,
          cpu_usec_exclusive: null,
          cpu_usec_shared: null,
          mem_peak_exclusive_bytes: null,
          mem_peak_shared_bytes: null,
          process_cpu_usec: null,
        },
      ],
      processes: [],
    },
  };
}

/** One attempt's whole-turn member execution window. */
function turnSummary(overrides: Partial<TurnResourceSummaryApi> = {}): TurnResourceSummaryApi {
  return {
    measurement_id: '00000000-0000-4000-8000-000000000001',
    state: 'final',
    source: 'kata-guest-member-window-v1',
    received_at: '2026-09-10T08:02:00Z',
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

beforeEach(() => {
  vi.clearAllMocks();
  // An assertion can fail before a queued response is consumed. Reset only
  // these API doubles so one test's one-shot response cannot reach the next.
  for (const read of [
    getAdminRun,
    getAdminAttemptResources,
    listMeasurements,
    measurements.getMeasurement,
  ]) {
    vi.mocked(read).mockReset();
  }
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  auth.id = 'admin-1';
  route.jobId = 'job-1';
  vi.mocked(getAdminRun).mockResolvedValue(detail());
  vi.mocked(getAdminAttemptResources).mockResolvedValue(resources());
  // The header's Startup line reads the latest run's startup sample. Its default
  // answer here is "nothing stored", which is what a turn has while measurement
  // is off.
  vi.mocked(listMeasurements).mockResolvedValue({
    measurements: [],
    count: 0,
    limit: 5,
    next_cursor: null,
    empty_reason: 'no stored samples match this selection',
  });
});
afterEach(cleanup);

// The page says local times, with the zone named; these tests view it from New York.
inTimeZone('America/New_York');

describe('admin run observation', () => {
  it('shows the startup as one line that opens its breakdown', async () => {
    vi.mocked(listMeasurements).mockResolvedValue({
      measurements: [
        {
          measurement_id: 'msm_1',
          operation: 'attempt.startup',
          duration_us: 3_730_750,
          outcome: 'dispatched',
          collection_complete: true,
        } as never,
      ],
      count: 1,
      limit: 1,
      next_cursor: null,
    });
    render(<AdminRunPage />);
    const link = await screen.findByRole('link', { name: '3.73 s' });
    expect(link).toHaveAttribute('href', '/admin/measurements?measurement=msm_1');
    expect(screen.getByText('Startup', { selector: 'dt' })).toBeInTheDocument();
    expect(vi.mocked(listMeasurements).mock.calls[0][0]).toMatchObject({
      job_id: 'job-1',
      operation: ['attempt.startup'],
    });
    // A successful startup needs no word beside its duration.
    expect(screen.queryByText('OK')).not.toBeInTheDocument();
  });

  it('says a failed startup failed', async () => {
    vi.mocked(listMeasurements).mockResolvedValue({
      measurements: [
        {
          measurement_id: 'msm_2',
          operation: 'attempt.startup',
          duration_us: 60_403_510,
          outcome: 'failed',
          collection_complete: true,
        } as never,
      ],
      count: 1,
      limit: 1,
      next_cursor: null,
    });
    render(<AdminRunPage />);
    const link = await screen.findByRole('link', { name: '1 min 0 s' });
    expect(link.parentElement).toHaveTextContent('Failed');
  });

  it('shows where and when a single-run turn ran, its resource summary and tool-call evidence, and no startup line while measurement recorded nothing', async () => {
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
    expect(value('Session')).toHaveTextContent('thread-1');
    // A turn that ran once has no runs to tell apart.
    expect(screen.queryByText(/attempt/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Restarted/)).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();

    // Zero-coverage totals stay unavailable; timing provenance and incomplete
    // process evidence are exposed.
    await screen.findByText('Exact · hooks');
    expect(screen.getByText('Approximate · messages')).toBeInTheDocument();
    expect(screen.getByText('200ms')).toBeInTheDocument();
    expect(screen.getByText('0B')).toBeInTheDocument();
    expect(screen.getByText(/whole-sandbox totals were not collected/)).toBeInTheDocument();
    expect(screen.queryByText('16m 39s')).not.toBeInTheDocument();
    expect(screen.getByText(/2 events lost/)).toBeInTheDocument();
    expect(screen.getByText(/largest single process peak/)).toBeInTheDocument();

    // A concise resource summary with independent missing values.
    const panel = await screen.findByRole('group', { name: 'Resource summary' });
    expect(within(panel).getByText('Agent and tools')).toBeVisible();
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

    // No startup line while measurement recorded nothing.
    await waitFor(() => expect(listMeasurements).toHaveBeenCalled());
    expect(screen.queryByText('Startup', { selector: 'dt' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Startup measurement/)).not.toBeInTheDocument();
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
      expect(getAdminAttemptResources).toHaveBeenLastCalledWith(
        'job-1',
        20,
        expect.any(AbortSignal),
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh turn' }));
    await screen.findByText('host-c');
    await waitFor(() =>
      expect(getAdminAttemptResources).toHaveBeenLastCalledWith(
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

  it('heads a turn with its number, its session title linked under it, and gives its ID once', async () => {
    render(<AdminRunPage />);
    // Until the turn is read, the page is named for what it is.
    expect(screen.getByRole('heading', { level: 1, name: 'Turn details' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { level: 1, name: 'Turn 2' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Inspect parser' })).toHaveAttribute(
      'href',
      expect.stringMatching(/^\/admin\/sessions\/thread-1/),
    );
    expect(
      screen.getByText(
        'Inspect execution results, inference requests, and resource usage for this turn.',
      ),
    ).toBeInTheDocument();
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
    expect(screen.getByText('queued')).toBeInTheDocument();
    expect(screen.queryByText('Server', { selector: 'dt' })).not.toBeInTheDocument();
    expect(screen.queryByText('Started', { selector: 'dt' })).not.toBeInTheDocument();
  });

  it('rejects an owner without admin permission before any detail, resource or request read', () => {
    auth.access = { allowed: true, permissions: ['agent.use'] };
    render(<AdminRunPage />);
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    for (const fn of [getAdminRun, getAdminAttemptResources]) expect(fn).not.toHaveBeenCalled();
  });

  it('says the owner\u2019s provider bills a turn on their connection, with no cost figure', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(detail({ usage: usage() }));

    render(<AdminRunPage />);
    await screen.findByRole('heading', { name: 'Token usage' });
    const totals = within(screen.getByRole('table', { name: 'Token usage totals' }));
    expect(
      totals.getByRole('row', { name: 'Cost (USD) Billed by the owner’s provider' }),
    ).toBeVisible();
  });

  it('removes retained metadata when a run refresh receives 403', async () => {
    render(<AdminRunPage />);
    await screen.findByText('Inspect parser');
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
    vi.mocked(getAdminAttemptResources).mockRejectedValueOnce(new Error('Resource read failed'));
    render(<AdminRunPage />);
    await screen.findByText('Inspect parser');
    await screen.findByText('Resource read failed');
    vi.mocked(getAdminAttemptResources).mockRejectedValueOnce(
      new APIError('FORBIDDEN', 'Admin permission revoked', 403),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByText('Inspect parser')).not.toBeInTheDocument();
    expect(screen.queryByText('$0.00978569')).not.toBeInTheDocument();
  });

  it('says in one line that a turn restarted, keeps its summaries whole, and aborts an in-flight read when admin permission is lost', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(attemptsDetail());
    const pending = deferred<Awaited<ReturnType<typeof getAdminAttemptResources>>>();
    vi.mocked(getAdminAttemptResources).mockReturnValueOnce(pending.promise);
    const view = render(<AdminRunPage />);
    await screen.findByText('host-b');
    const note = screen.getByText(
      'Restarted once: the run on host-a stopped responding (Sep 10, 2026, 4:02:00 AM EDT).',
    );
    expect(note).toBeVisible();
    // Which sections cover which runs is on hover, not another paragraph.
    expect(note).toHaveAttribute(
      'title',
      'Resources and startup show the latest run; turn statistics and token usage cover every run.',
    );
    expect(screen.queryByRole('button', { name: /Previous attempts/ })).not.toBeInTheDocument();
    // Both summary sections describe the entire turn, every run included.
    expect(getAdminRun).toHaveBeenCalledTimes(1);
    expect(screen.getByText('27m 47s')).toBeVisible();
    expect(screen.getByText('257 tok/s')).toBeVisible();
    expect(
      within(screen.getByRole('table', { name: 'Token usage totals' })).getByRole('row', {
        name: 'Input tokens 20,374',
      }),
    ).toBeVisible();
    await waitFor(() => expect(getAdminAttemptResources).toHaveBeenCalled());
    auth.access = { allowed: true, permissions: ['agent.use'] };
    view.rerender(<AdminRunPage />);
    expect(vi.mocked(getAdminAttemptResources).mock.lastCall?.[2]?.aborted).toBe(true);
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
    view.rerender(<AdminRunPage />);
    await screen.findByText('host-b');
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });

  it('does not blame the model provider when the agent’s own server failed', async () => {
    vi.mocked(getAdminRun).mockResolvedValue(
      detail({ run: run({ state: 'failed' }), failure: { reason: 'agent_server_failed' } }),
    );
    render(<AdminRunPage />);
    const failure = within(await screen.findByRole('region', { name: 'Why it failed' }));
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
        usage: {
          runtime: {
            input_tokens: null,
            output_tokens: null,
            cache_read_tokens: null,
          },
        },
      }),
    );
    render(<AdminRunPage />);
    const failure = within(await screen.findByRole('region', { name: 'Why it failed' }));
    expect(
      failure.getByText(
        'The agent exited before it finished the turn. It exited with code 137: the system killed it, often for running out of memory.',
      ),
    ).toBeVisible();
    expect(
      failure.getByText(/do not show the failure message or the agent’s last output/),
    ).toBeVisible();
    // Nothing measured reads as one line each, not a column of gaps.
    const statistics = within(screen.getByRole('region', { name: 'Turn statistics' }));
    expect(
      statistics.getByText(
        'Unavailable: the turn recorded no agent activity to estimate them from.',
      ),
    ).toBeVisible();
    expect(statistics.queryByText('Unavailable')).not.toBeInTheDocument();
    const tokens = within(screen.getByRole('region', { name: 'Token usage' }));
    expect(
      tokens.getByText('Unavailable: the agent reported no token usage for this turn.'),
    ).toBeVisible();
    expect(screen.queryByRole('table', { name: 'Token usage totals' })).not.toBeInTheDocument();
  });

  it('has no failure section for a turn that did not fail', async () => {
    render(<AdminRunPage />);
    await screen.findByText('Inspect parser');
    expect(screen.queryByRole('region', { name: 'Why it failed' })).not.toBeInTheDocument();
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
    expect(server).toHaveAttribute('href', '/admin/hosts');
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

  it('aborts its reads when navigating to another turn', async () => {
    vi.mocked(getAdminRun).mockResolvedValueOnce(attemptsDetail());
    const pending = deferred<Awaited<ReturnType<typeof getAdminAttemptResources>>>();
    vi.mocked(getAdminAttemptResources).mockReturnValueOnce(pending.promise);
    const view = render(<AdminRunPage />);
    await screen.findByText('host-b');
    await waitFor(() => expect(getAdminAttemptResources).toHaveBeenCalled());
    const firstRead = vi.mocked(getAdminAttemptResources).mock.lastCall![2];

    route.jobId = 'job-2';
    vi.mocked(getAdminRun).mockResolvedValueOnce(
      detail({
        run: run({ id: 'job-2', title: 'Second run' }),
        attempts: [{ ...detail().attempts[0], attempt_id: 40, host: 'host-d' }],
      }),
    );
    view.rerender(<AdminRunPage />);
    await screen.findByText('host-d');
    expect(firstRead?.aborted).toBe(true);
    expect(screen.queryByText(/Restarted/)).not.toBeInTheDocument();
    await waitFor(() =>
      expect(getAdminAttemptResources).toHaveBeenLastCalledWith(
        'job-2',
        40,
        expect.any(AbortSignal),
      ),
    );
  });
});
