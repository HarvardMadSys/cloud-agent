// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentTrajectoryTimings, type AgentJobApi } from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { TrajectoryTimeBreakdown } from './TrajectoryTimeBreakdown';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});
vi.mock('@/lib/api/agents', () => ({
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE: 100,
  getAgentTrajectoryTimings: vi.fn(),
}));
beforeEach(() => {
  vi.mocked(getAgentTrajectoryTimings)
    .mockReset()
    .mockRejectedValue(new APIError('UNKNOWN_ERROR', 'Not found', 405));
});

function job(overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    id: 'job-1',
    turn_no: 1,
    telemetry_attempt_id: 2,
    duration_ms: 60_000,
    attempt_telemetry: [
      {
        attempt_id: 2,
        attempt_no: 1,
        duration_ms: 60_000,
        continuity_mode: null,
        context_status: null,
      },
    ],
    resources: {
      tool_time_ms: 15_000,
      tool_calls: [
        { tool_use_id: 'a', timing_source: 'exact', duration_ms: 10_000 },
        { tool_use_id: 'b', timing_source: 'exact', duration_ms: 10_000 },
      ],
    },
    ...overrides,
  } as AgentJobApi;
}

function value(label: string): string | null {
  return screen.getByText(label).parentElement!.querySelector('dd')!.textContent;
}

describe('TrajectoryTimeBreakdown', () => {
  it('loads one hundred three-attempt turns with one compact request', async () => {
    const jobs = Array.from({ length: 100 }, (_, index) =>
      job({
        id: `job-${index + 1}`,
        turn_no: index + 1,
        state: 'succeeded',
        revision: 1,
        current_attempt_id: index * 3 + 3,
        telemetry_attempt_id: null,
        duration_ms: null,
        attempt_telemetry: [],
        resources: null,
      }),
    );
    vi.mocked(getAgentTrajectoryTimings).mockResolvedValue({
      jobs: jobs.map((item, jobIndex) => ({
        job_id: item.id,
        attempts: Array.from({ length: 3 }, (_, attemptIndex) => ({
          attempt_id: jobIndex * 3 + attemptIndex + 1,
          attempt_no: attemptIndex + 1,
          continuity_mode: null,
          context_status: null,
          duration_ms: 1_000,
          tool_time_ms: 100,
          tool_calls_truncated: false,
          tool_timing_exact: true,
        })),
      })),
    });

    render(<TrajectoryTimeBreakdown jobs={jobs} />);

    await waitFor(() => expect(value('Recorded execution')).toBe('5m'));
    expect(value('Using tools')).toBe('30s');
    expect(value('Other work')).toBe('4m 30s');
    expect(getAgentTrajectoryTimings).toHaveBeenCalledOnce();
    expect(getAgentTrajectoryTimings).toHaveBeenCalledWith(
      jobs.map((item) => item.id),
      expect.any(AbortSignal),
    );
  });

  it('preserves compact message-timing and truncation semantics', async () => {
    const first = job({ resources: null });
    const second = job({ id: 'job-2', turn_no: 2, resources: null });
    vi.mocked(getAgentTrajectoryTimings).mockResolvedValue({
      jobs: [
        {
          job_id: first.id,
          attempts: [
            {
              ...first.attempt_telemetry[0],
              tool_time_ms: 15_000,
              tool_calls_truncated: false,
              tool_timing_exact: false,
            },
          ],
        },
        {
          job_id: second.id,
          attempts: [
            {
              ...second.attempt_telemetry[0],
              tool_time_ms: 15_000,
              tool_calls_truncated: true,
              tool_timing_exact: true,
            },
          ],
        },
      ],
    });

    render(<TrajectoryTimeBreakdown jobs={[first, second]} />);

    await waitFor(() => expect(value('Using tools')).toBe('≥ ≈ 15s'));
    expect(value('Recorded execution')).toBe('2m');
    expect(value('Other work')).toBe('—');
  });

  it('uses the recorded union of overlapping calls and excludes gaps between turns', () => {
    render(<TrajectoryTimeBreakdown jobs={[job(), job({ id: 'job-2', turn_no: 2 })]} />);
    expect(value('Recorded execution')).toBe('2m');
    expect(value('Using tools')).toBe('30s');
    expect(value('Other work')).toBe('1m 30s');
    expect(screen.getByText('By run and attempt (2)')).toBeInTheDocument();
    expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(3);
  });

  it('includes retry execution without assigning selected resources to the earlier attempt', () => {
    const retry = job();
    retry.attempt_telemetry.unshift({
      attempt_id: 1,
      attempt_no: 0,
      duration_ms: 30_000,
      continuity_mode: null,
      context_status: null,
    });
    render(<TrajectoryTimeBreakdown jobs={[retry]} />);
    expect(value('Recorded execution')).toBe('1m 30s');
    expect(value('Using tools')).toBe('≥ 15s');
    expect(value('Other work')).toBe('—');
    const row = screen.getByRole('rowheader', { name: '1 / 0' }).parentElement!;
    expect(within(row).getAllByText('—')).toHaveLength(2);
  });

  it('says on hover what each total counts, naming the Context numbers that differ', () => {
    render(<TrajectoryTimeBreakdown jobs={[job()]} />);
    const tip = (label: string) => screen.getByText(label).parentElement!.getAttribute('title');
    expect(tip('Recorded execution')).toMatch(/^From each run’s start to its end/);
    expect(tip('Recorded execution')).toMatch(/Context’s active time is shorter/);
    expect(tip('Using tools')).toMatch(/Context’s Tool runs times the same calls/);
    expect(tip('Other work')).toMatch(/^Recorded execution minus the time using tools/);
  });

  it('marks timing derived from messages as approximate', () => {
    const approximate = job();
    approximate.resources!.tool_calls![0].timing_source = 'message';
    render(<TrajectoryTimeBreakdown jobs={[approximate]} />);
    expect(value('Using tools')).toBe('≈ 15s');
    expect(value('Other work')).toBe('≈ 45s');
  });

  it('does not treat absent or truncated tool measurements as zero', () => {
    const truncated = job();
    truncated.resources!.tool_calls_truncated = true;
    render(<TrajectoryTimeBreakdown jobs={[truncated, job({ resources: null })]} />);
    expect(value('Using tools')).toBe('—');
    expect(value('Other work')).toBe('—');
  });

  it('preserves measured zero and rejects an impossible remainder', () => {
    const zero = job();
    zero.resources!.tool_time_ms = 0;
    const { rerender } = render(<TrajectoryTimeBreakdown jobs={[zero]} />);
    expect(value('Using tools')).toBe('0ms');
    expect(value('Other work')).toBe('1m');
    zero.resources!.tool_time_ms = 70_000;
    rerender(<TrajectoryTimeBreakdown jobs={[{ ...zero }]} />);
    expect(value('Other work')).toBe('—');
  });

  it('shows an unavailable state before execution timing arrives', () => {
    render(<TrajectoryTimeBreakdown jobs={[]} />);
    expect(screen.getByText('Timing not recorded yet.')).toBeInTheDocument();
  });

  it('keeps a historical turn with missing timing in the coverage of the total', async () => {
    render(
      <TrajectoryTimeBreakdown
        jobs={[
          job(),
          job({
            id: 'missing',
            state: 'succeeded',
            attempt_telemetry: [],
            telemetry_attempt_id: null,
            resources: null,
          }),
        ]}
      />,
    );
    await waitFor(() =>
      expect(getAgentTrajectoryTimings).toHaveBeenCalledWith(
        ['job-1', 'missing'],
        expect.any(AbortSignal),
      ),
    );
    expect(value('Recorded execution')).toBe('≥ 1m');
    expect(value('Using tools')).toBe('≥ 15s');
    expect(value('Other work')).toBe('—');
  });

  it('writes a lane colour as a swatch beside the label, never on the number', () => {
    const zero = job();
    zero.resources!.tool_time_ms = 0;
    render(<TrajectoryTimeBreakdown jobs={[zero, job({ id: 'missing', resources: null })]} />);

    const tools = screen.getByText('Using tools').parentElement!;
    // A floor of no tool time is not a warning.
    expect(within(tools).getByText('≥ 0ms')).not.toHaveClass('text-amber-600');
    expect(within(tools).getByText('≥ 0ms').className).not.toMatch(/amber|violet/);
    expect(tools.querySelector('dt span.bg-amber-400')).not.toBeNull();
  });

  it('counts a running attempt up from its recorded start', () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(Date.parse('2026-08-19T10:01:46.400Z'));
    const finished = job();
    const running = job({
      id: 'job-2',
      turn_no: 2,
      state: 'running',
      current_attempt_id: 7,
      telemetry_attempt_id: 7,
      started_at: '2026-08-19T10:00:00.000Z',
      finished_at: null,
      duration_ms: null,
      attempt_telemetry: [
        {
          attempt_id: 7,
          attempt_no: 1,
          duration_ms: null,
          continuity_mode: null,
          context_status: null,
        },
      ],
      resources: null,
    });
    render(<TrajectoryTimeBreakdown jobs={[finished, running]} />);

    // One minute finished, and the running attempt's whole seconds so far.
    expect(value('Recorded execution')).toBe('2m 46s');
    expect(document.querySelector('[data-live-dot]')).not.toBeNull();
    expect(screen.getByText(/counts up while a run is going/)).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(2_000);
    });
    expect(value('Recorded execution')).toBe('2m 48s');
    // The running attempt has no remainder yet.
    expect(value('Other work')).toBe('—');
  });

  it('reads the clock afresh when an attempt starts running after the card was drawn', () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(Date.parse('2026-08-19T10:00:00.000Z'));
    const finished = job();
    const { rerender } = render(<TrajectoryTimeBreakdown jobs={[finished]} />);
    expect(value('Recorded execution')).toBe('1m');

    // Five minutes later, with nothing running in between to tick the clock,
    // a new turn has been going for ten seconds.
    vi.setSystemTime(Date.parse('2026-08-19T10:05:00.000Z'));
    const running = job({
      id: 'job-2',
      turn_no: 2,
      state: 'running',
      current_attempt_id: 7,
      telemetry_attempt_id: 7,
      started_at: '2026-08-19T10:04:50.000Z',
      finished_at: null,
      duration_ms: null,
      attempt_telemetry: [
        {
          attempt_id: 7,
          attempt_no: 1,
          duration_ms: null,
          continuity_mode: null,
          context_status: null,
        },
      ],
      resources: null,
    });
    rerender(<TrajectoryTimeBreakdown jobs={[finished, running]} />);

    expect(value('Recorded execution')).toBe('1m 10s');
  });

  it('leaves a running attempt out when its row does not say when it started', () => {
    const running = job({
      id: 'job-2',
      turn_no: 2,
      state: 'running',
      current_attempt_id: 7,
      telemetry_attempt_id: 7,
      started_at: null,
      duration_ms: null,
      attempt_telemetry: [
        {
          attempt_id: 7,
          attempt_no: 1,
          duration_ms: null,
          continuity_mode: null,
          context_status: null,
        },
      ],
      resources: null,
    });
    render(<TrajectoryTimeBreakdown jobs={[job(), running]} />);

    expect(value('Recorded execution')).toBe('≥ 1m');
    expect(document.querySelector('[data-live-dot]')).toBeNull();
  });
});
