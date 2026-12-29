// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState, type ComponentProps } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentAttemptTelemetry,
  getAgentTrajectoryTimings,
  type AgentAttemptTelemetryApi,
  type AgentJobApi,
  type AttemptResourcesApi,
} from '@/lib/api/agents';
import { readAnswered } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';
import { deferred } from '@/test/deferred';
import { storedOnClock as record } from '@/test/storedEvents';
import { AgentReadProvider } from '../AgentReadProvider';
import { ConversationMetricsProvider } from '../job-detail/conversationMetrics';
import { RunDetails } from './RunDetails';
import { StepTabs } from './StepDetailParts';
import { RUN_TABS, type RunTab } from './trajectoryInspectorTabs';
import type { StoredEvent } from './trajectorySteps';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/lib/api/agents', () => ({
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE: 100,
  getAgentAttemptTelemetry: vi.fn(),
  getAgentJobUsage: () => new Promise(() => {}),
  getAgentTrajectoryTimings: vi.fn(),
}));

const read = vi.mocked(getAgentAttemptTelemetry);
const timings = vi.mocked(getAgentTrajectoryTimings);

beforeEach(() => {
  read.mockReset();
  timings.mockReset();
});
afterEach(cleanup);

const RESOURCES: AttemptResourcesApi = {
  cpu_usec: 2_500_000,
  mem_peak_bytes: 64 * 1024 * 1024,
  net_rx_bytes: 2048,
  net_tx_bytes: 1024,
  mem_avg_bytes: null,
  io_read_bytes: null,
  io_write_bytes: null,
  sample_count: 5,
  coverage: 0.5,
  sampler_version: '1',
  tool_time_ms: 3000,
  tool_calls: [
    {
      call_seq: 1,
      tool_use_id: 'c1',
      tool_name: 'Bash',
      timing_source: 'exact',
      started_at: null,
      duration_ms: 3000,
      sample_count: 3,
      overlap_n: 1,
      measured_span_ms: 3000,
      cpu_usec_exclusive: 1_500_000,
      cpu_usec_shared: null,
      mem_peak_exclusive_bytes: 32 * 1024 * 1024,
      mem_peak_shared_bytes: null,
      process_count: 1,
      process_cpu_usec: null,
      process_mem_peak_bytes: null,
      process_io_read_bytes: null,
      process_io_write_bytes: null,
      process_resources_partial: false,
    },
  ],
  process_observer: 'exec',
  process_observation_complete: false,
  process_events_lost: 0,
  tool_calls_truncated: false,
  processes_truncated: false,
  turn_summary: null,
  processes: [
    {
      process_seq: 1,
      uid: 1000,
      tgid: 42,
      ppid: 1,
      observed_fork: true,
      observed_exec: true,
      observed_exit: true,
      pid: 42,
      comm: 'make',
      executable: '/usr/bin/make',
      started_at: null,
      started_offset_ms: 100,
      duration_ms: 2900,
      cpu_usec: 1_500_000,
      mem_peak_bytes: null,
      io_read_bytes: null,
      io_write_bytes: null,
      io_rchar_bytes: null,
      io_wchar_bytes: null,
      exit_code: 0,
      tool_call_seqs: [1],
    },
  ],
};

function telemetry(
  attempt_id: number,
  resources: AttemptResourcesApi | null = RESOURCES,
): AgentAttemptTelemetryApi {
  return {
    attempt_id,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    started_at: null,
    duration_ms: 10_000,
    resources,
  };
}

const calls = (attempt_id: number) => [
  record(1, 'tool_use', { id: 'c1', name: 'Bash', input: { command: 'make' } }, { attempt_id }),
  record(4, 'tool_result', { tool_use_id: 'c1', content: 'ok' }, { attempt_id }),
];

/** A turn as the conversation lists it: its attempts are numbered by the timing read alone. */
const row = (fields: Partial<AgentJobApi> = {}): AgentJobApi =>
  jobRow({
    id: 'job-1',
    repo: 'acme/widgets',
    turn_no: 1,
    revision: 1,
    state: 'succeeded',
    attempt_telemetry: [],
    ...fields,
  });

interface Shown {
  job?: AgentJobApi;
  events?: StoredEvent[];
  eventsLoading?: boolean;
  eventsFailed?: boolean;
}

function panel(
  { job = row(), events = [], ...reading }: Shown,
  jobs: AgentJobApi[],
  tabs: Pick<ComponentProps<typeof RunDetails>, 'tab' | 'onSelectTab'> = {
    tab: 'measurements',
    onSelectTab: vi.fn(),
  },
) {
  return (
    <AgentReadProvider>
      <ConversationMetricsProvider
        job={{ state: 'done', conversationState: 'idle' }}
        jobs={jobs}
        getSteps={() => []}
      >
        <RunDetails
          jobId="job-1"
          turnNo={1}
          onOpenGitDiff={() => {}}
          {...{ job, events, ...tabs, ...reading }}
        />
      </ConversationMetricsProvider>
    </AgentReadProvider>
  );
}

/** `ids` are the turn's attempts in order, as the timing read lists them. */
async function show(ids: number[], shown: Shown = {}) {
  timings.mockImplementation(async (jobIds) => ({
    jobs: jobIds.map((job_id) => ({
      job_id,
      attempts: ids.map((attempt_id, index) => ({
        attempt_id,
        attempt_no: index + 1,
        continuity_mode: null,
        context_status: null,
        started_at: null,
        finished_at: null,
        duration_ms: 10_000,
        tool_time_ms: null,
        tool_calls_truncated: false,
        tool_timing_exact: false,
      })),
    })),
  }));
  const draw = (next: Shown) => {
    const given = { job: row({ current_attempt_id: ids.at(-1) ?? null }), ...next };
    return panel({ events: ids.flatMap(calls), ...given }, [given.job]);
  };
  const view = render(draw(shown));
  await act(async () => {});
  return (next: Shown) => act(async () => view.rerender(draw(next)));
}

const running = (current_attempt_id = 7) => row({ state: 'running', current_attempt_id });

it('shows what was measured of the run, of each call and of each program', async () => {
  read.mockResolvedValue(telemetry(7));
  await show([7]);

  const table = await screen.findByRole('region', { name: 'Tool call measurements' });
  expect(within(table).getByText('Bash')).toBeInTheDocument();
  expect(within(table).getByText('3s')).toBeInTheDocument();
  expect(within(table).getByText('32MB')).toBeInTheDocument();
  expect(screen.getByText(/peak memory/)).toBeInTheDocument();
  expect(screen.getByText(/network/)).toBeInTheDocument();
  expect(screen.getByText(/using tools/)).toBeInTheDocument();
  const programs = screen.getByRole('region', { name: 'Process details' });
  expect(within(programs).getByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.getByText('Process data is incomplete.')).toBeInTheDocument();
  // The share that was sampled needs no click here.
  expect(screen.getByRole('note')).toHaveTextContent('50%');
});

it('says so when the run made more calls than the host kept', async () => {
  read.mockResolvedValue(telemetry(7, { ...RESOURCES, tool_calls_truncated: true }));
  await show([7]);

  expect(
    await screen.findByText('This run made more calls than are listed here.'),
  ).toBeInTheDocument();
});

it('shows every attempt of a retried run, each with its own figures', async () => {
  read.mockImplementation(async (_job, attemptId) => telemetry(attemptId));
  await show([7, 9]);

  expect(await screen.findAllByRole('region', { name: 'Tool call measurements' })).toHaveLength(2);
  expect(screen.getAllByRole('region', { name: 'Process details' })).toHaveLength(2);
  expect(screen.getByRole('heading', { name: 'Attempt 1' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Attempt 2' })).toBeInTheDocument();
  expect(read.mock.calls.map(([, attemptId]) => attemptId)).toEqual([7, 9]);
});

it('lists the calls while the figures load, and offers to read them again when they cannot be read', async () => {
  const figures = deferred<AgentAttemptTelemetryApi>();
  read.mockReturnValueOnce(figures.promise);
  await show([7]);
  expect(screen.getByRole('status')).toHaveTextContent('Loading this run’s details…');
  // The records still say which calls were made and how long they took.
  const table = screen.getByRole('region', { name: 'Tool call measurements' });
  expect(within(table).getByText('3s')).toBeInTheDocument();

  await act(async () => figures.reject(new APIError('No', 'INTERNAL_ERROR', 500)));
  expect(screen.getByText(/Could not load this run’s details/)).toBeInTheDocument();
  expect(table).toBeInTheDocument();

  read.mockResolvedValue(telemetry(7));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.queryByText(/Could not load/)).not.toBeInTheDocument();
});

it('lists the calls while the server does not answer', async () => {
  read.mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502', 502));
  await show([7]);

  expect(screen.getByRole('status')).toHaveTextContent('Loading this run’s details…');
  expect(screen.getByRole('region', { name: 'Tool call measurements' })).toBeInTheDocument();

  read.mockResolvedValue(telemetry(7));
  act(() => readAnswered());
  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
});

it('keeps the figures it has when they cannot be read again', async () => {
  read.mockResolvedValueOnce(telemetry(7));
  const update = await show([7], { job: running() });
  read.mockRejectedValueOnce(new APIError('No', 'INTERNAL_ERROR', 500));

  await update({ job: row({ revision: 2, current_attempt_id: 7 }) });
  expect(await screen.findByText(/Could not load this run’s details/)).toBeInTheDocument();
  expect(screen.getByText(/peak memory/)).toBeInTheDocument();
});

it('refuses the figures of another attempt', async () => {
  read.mockResolvedValue(telemetry(8));
  await show([7]);

  expect(await screen.findByText(/Could not load this run’s details/)).toBeInTheDocument();
});

it('says what was not measured and that no call was made', async () => {
  read.mockResolvedValue(telemetry(7, null));
  await show([7], { events: [] });

  expect(await screen.findByText('CPU, memory and network were not measured.')).toBeInTheDocument();
  expect(screen.getByText('No tool calls were recorded.')).toBeInTheDocument();
});

it('leaves out a figure that was not measured rather than showing zero', async () => {
  read.mockResolvedValue(
    telemetry(7, { ...RESOURCES, cpu_usec: null, net_rx_bytes: null, net_tx_bytes: null }),
  );
  await show([7]);

  const line = (await screen.findByText(/peak memory/)).closest('p')!;
  expect(line).toHaveTextContent(/^peak memory 64MB$/);
});

it('does not say that no call was made when the sandbox measured one', async () => {
  read.mockResolvedValue(telemetry(7));
  await show([7], { events: [] });

  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
});

it('reads nothing for a run without an attempt', async () => {
  await show([]);

  expect(screen.getByText('This run has no recorded attempts.')).toBeInTheDocument();
  expect(read).not.toHaveBeenCalled();
});

it('lists the attempt the row names when neither the timings nor the events came', async () => {
  timings.mockRejectedValue(new APIError('INTERNAL_ERROR', 'No', 500));
  read.mockResolvedValue(telemetry(7));
  const job = row({ current_attempt_id: 7 });
  render(panel({ job }, [job]));
  expect(await screen.findByText(/peak memory/)).toBeInTheDocument();
  expect(screen.queryByText('This run has no recorded attempts.')).toBeNull();
});

it('moves the focus to the tab that "Open tab" opens', async () => {
  read.mockResolvedValue(telemetry(7));
  function Tabs() {
    const [tab, setTab] = useState<RunTab>('overview');
    return (
      <>
        <StepTabs idPrefix="run-job-1" tabs={RUN_TABS} active={tab} onSelect={setTab} />
        {panel({}, [row()], { tab, onSelectTab: setTab })}
      </>
    );
  }
  render(<Tabs />);
  const section = screen
    .getByRole('heading', { name: 'Measurements' })
    .closest('section') as HTMLElement;
  fireEvent.click(within(section).getByRole('button', { name: 'Open tab' }));
  expect(screen.getByRole('tab', { name: 'Measurements' })).toHaveFocus();
});

it('lists an attempt of an earlier turn that stored no event, by its number', async () => {
  read.mockImplementation(async (_job, attemptId) => telemetry(attemptId));
  await show([41, 43], { events: calls(43) });

  expect(await screen.findByRole('heading', { name: 'Attempt 1' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Attempt 2' })).toBeInTheDocument();
  expect(screen.queryByText(/Attempt ID/)).not.toBeInTheDocument();
});

it('keeps the numbers while the attempts’ timing is read again', async () => {
  read.mockImplementation(async (_job, attemptId) => telemetry(attemptId));
  const update = await show([41, 43]);
  timings.mockReturnValue(new Promise(() => {}));

  await update({ job: row({ revision: 2, current_attempt_id: 43 }) });
  expect(screen.getByRole('heading', { name: 'Attempt 1' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Attempt 2' })).toBeInTheDocument();
});

it('says of a running attempt that its figures are still to come', async () => {
  read.mockImplementation(async (_job, attemptId) => telemetry(attemptId, null));
  await show([5, 7], { job: running() });

  expect(screen.getByText(/network are reported when the run ends/)).toBeInTheDocument();
  // The attempt before it has ended.
  expect(screen.getAllByText('CPU, memory and network were not measured.')).toHaveLength(1);
});

it('says nothing is running for a turn that waits for its next attempt', async () => {
  read.mockResolvedValue(telemetry(7, null));
  await show([7], { job: row({ state: 'queued', current_attempt_id: 7 }) });

  expect(screen.getByText('CPU, memory and network were not measured.')).toBeInTheDocument();
});

it('keeps the opened calls when the run ends, and reads only the attempt that ran again', async () => {
  read.mockImplementation(async (_job, attemptId) =>
    telemetry(attemptId, attemptId === 7 ? null : RESOURCES),
  );
  const update = await show([5, 7], { job: running() });
  const tables = screen.getAllByRole('region', { name: 'Tool call measurements' });
  const call = tables[1].querySelector('details')!;
  call.open = true;
  read.mockClear();
  const figures = deferred<AgentAttemptTelemetryApi>();
  read.mockReturnValue(figures.promise);

  await update({ job: row({ revision: 2, current_attempt_id: 7 }) });
  expect(read.mock.calls.map(([, attemptId]) => attemptId)).toEqual([7]);
  expect(call).toBeInTheDocument();
  // The figures of the attempt that had ended stay as they are.
  expect(screen.getAllByText('/usr/bin/make')).toHaveLength(1);

  await act(async () => figures.resolve(telemetry(7)));
  await waitFor(() => expect(screen.getAllByText('/usr/bin/make')).toHaveLength(2));
  expect(call).toBeInTheDocument();
  expect(call.open).toBe(true);
});

it('does not say that no call was made before the events are read', async () => {
  read.mockResolvedValue(telemetry(7, null));
  const update = await show([7], { events: [], eventsLoading: true });
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
  expect(screen.getByText('Loading this run’s details…')).toBeInTheDocument();

  await update({ events: [], eventsFailed: true });
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
  expect(screen.getByText(/records could not all be read/)).toBeInTheDocument();

  await update({ events: [] });
  expect(screen.getByText('No tool calls were recorded.')).toBeInTheDocument();
});

it('does not say that a run has no attempts before the events are read', async () => {
  await show([], { events: [], eventsLoading: true });

  expect(screen.queryByText('This run has no recorded attempts.')).not.toBeInTheDocument();
  expect(screen.getByText('Loading this run’s details…')).toBeInTheDocument();
});
