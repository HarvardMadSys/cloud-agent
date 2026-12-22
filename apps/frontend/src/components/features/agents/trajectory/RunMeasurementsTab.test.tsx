// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentAttemptTelemetry,
  type AgentAttemptTelemetryApi,
  type AttemptResourcesApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { storedOnClock as record } from '@/test/storedEvents';
import { RunMeasurementsTab } from './RunMeasurementsTab';

vi.mock('@/lib/api/agents', () => ({ getAgentAttemptTelemetry: vi.fn() }));

const read = vi.mocked(getAgentAttemptTelemetry);

beforeEach(() => void read.mockReset());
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
      duration_ms: 3000,
      sample_count: 3,
      overlap_n: 1,
      measured_span_ms: 3000,
      cpu_usec_exclusive: 1_500_000,
      cpu_usec_shared: null,
      mem_peak_exclusive_bytes: 32 * 1024 * 1024,
      mem_peak_shared_bytes: null,
      process_count: 1,
    },
  ],
  process_observer: 'exec',
  process_observation_complete: false,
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
      started_offset_ms: 100,
      duration_ms: 2900,
      cpu_usec: 1_500_000,
      mem_peak_bytes: null,
      io_read_bytes: null,
      io_write_bytes: null,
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
    duration_ms: 10_000,
    resources,
  };
}

const calls = (attempt_id: number) => [
  record(1, 'tool_use', { id: 'c1', name: 'Bash', input: { command: 'make' } }, { attempt_id }),
  record(4, 'tool_result', { tool_use_id: 'c1', content: 'ok' }, { attempt_id }),
];

function show(ids: number[], events = ids.map((id) => [id, calls(id)] as [number, never])) {
  render(
    <RunMeasurementsTab
      turnNo={1}
      jobId="job-1"
      state="done"
      attempts={events}
      attemptNumbers={new Map(ids.map((id, index) => [id, index + 1]))}
    />,
  );
}

it('shows what was measured of the run, of each call and of each program', async () => {
  read.mockResolvedValue(telemetry(7));
  show([7]);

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
  show([7]);

  expect(
    await screen.findByText('This run made more calls than are listed here.'),
  ).toBeInTheDocument();
});

it('shows every attempt of a retried run, each with its own figures', async () => {
  read.mockImplementation(async (_job, attemptId) => telemetry(attemptId));
  show([7, 9]);

  expect(await screen.findAllByRole('region', { name: 'Tool call measurements' })).toHaveLength(2);
  expect(screen.getAllByRole('region', { name: 'Process details' })).toHaveLength(2);
  expect(screen.getByRole('heading', { name: 'Attempt 1' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Attempt 2' })).toBeInTheDocument();
  expect(read.mock.calls.map(([, attemptId]) => attemptId)).toEqual([7, 9]);
});

it('says so while the figures load, and offers to read them again when they cannot be read', async () => {
  read.mockRejectedValueOnce(new APIError('No', 'INTERNAL_ERROR', 500));
  show([7]);
  expect(screen.getByRole('status')).toHaveTextContent('Loading this run’s details…');

  expect(await screen.findByText(/Could not load this run’s details/)).toBeInTheDocument();
  // The records still say which calls were made and how long they took.
  expect(screen.getByRole('region', { name: 'Tool call measurements' })).toBeInTheDocument();

  read.mockResolvedValue(telemetry(7));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.queryByText(/Could not load/)).not.toBeInTheDocument();
});

it('refuses the figures of another attempt', async () => {
  read.mockResolvedValue(telemetry(8));
  show([7]);

  expect(await screen.findByText(/Could not load this run’s details/)).toBeInTheDocument();
});

it('says what was not measured and that no call was made', async () => {
  read.mockResolvedValue(telemetry(7, null));
  show([7], []);

  expect(await screen.findByText('CPU, memory and network were not measured.')).toBeInTheDocument();
  expect(screen.getByText('No tool calls were recorded.')).toBeInTheDocument();
});

it('does not say that no call was made when the sandbox measured one', async () => {
  read.mockResolvedValue(telemetry(7));
  show([7], []);

  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
});

it('reads nothing for a run without an attempt', () => {
  show([]);

  expect(screen.getByText('This run has no recorded attempts.')).toBeInTheDocument();
  expect(read).not.toHaveBeenCalled();
});
