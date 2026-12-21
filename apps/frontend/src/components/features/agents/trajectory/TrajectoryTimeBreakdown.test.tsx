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

/** A number's term, which the per-attempt table's column headers repeat. */
function term(label: string): HTMLElement {
  return screen.getByText(label, { selector: 'dt' });
}

function value(label: string): string | null {
  return term(label).parentElement!.querySelector('dd')!.textContent;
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

    await waitFor(() => expect(value('Elapsed')).toBe('5m'));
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
    expect(value('Elapsed')).toBe('2m');
    expect(value('Other work')).toBe('—');
  });

  it('uses the recorded union of overlapping calls and excludes gaps between turns', () => {
    render(<TrajectoryTimeBreakdown jobs={[job(), job({ id: 'job-2', turn_no: 2 })]} />);
    expect(value('Elapsed')).toBe('2m');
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
    expect(value('Elapsed')).toBe('1m 30s');
    expect(value('Using tools')).toBe('≥ 15s');
    expect(value('Other work')).toBe('—');
    const row = screen.getByRole('rowheader', { name: '1 / 0' }).parentElement!;
    expect(within(row).getAllByText('—')).toHaveLength(2);
  });

  it('says on hover what each number counts, and that Context shows the same Elapsed', () => {
    render(<TrajectoryTimeBreakdown jobs={[job()]} />);
    const tip = (label: string) => term(label).parentElement!.getAttribute('title');
    expect(tip('Elapsed')).toMatch(/^From each run’s start to its end/);
    expect(tip('Elapsed')).toMatch(/The Trajectory, Context and the line under the composer/);
    expect(tip('Using tools')).toMatch(/Context’s Tool runs times the same calls/);
    expect(tip('Other work')).toMatch(/^Elapsed minus the time using tools/);
    // No paragraph under the numbers explains them.
    expect(screen.queryByText(/overlapping calls once/)).not.toBeInTheDocument();
  });

  it('draws the two parts as shares of one bar under Elapsed', () => {
    render(<TrajectoryTimeBreakdown jobs={[job()]} />);
    const bar = document.querySelector<HTMLElement>('[data-time-bar]')!;
    const [tools, other] = [...bar.children] as HTMLElement[];
    // 15s of tools and 45s of other work in a minute.
    expect(tools.style.width).toBe('25%');
    expect(other.style.width).toBe('75%');
    expect(bar).toHaveAttribute('aria-hidden', 'true');
  });

  it('draws no bar while a part is unknown', () => {
    render(<TrajectoryTimeBreakdown jobs={[job({ resources: null })]} />);
    expect(value('Other work')).toBe('—');
    expect(document.querySelector('[data-time-bar]')).toBeNull();
  });

  it('marks timing derived from messages as approximate, and says so on hover', () => {
    const approximate = job();
    approximate.resources!.tool_calls![0].timing_source = 'message';
    render(<TrajectoryTimeBreakdown jobs={[approximate]} />);
    expect(value('Using tools')).toBe('≈ 15s');
    expect(value('Other work')).toBe('≈ 45s');
    expect(term('Using tools').parentElement!.getAttribute('title')).toMatch(
      /≈ uses message timing/,
    );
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
    expect(value('Elapsed')).toBe('≥ 1m');
    expect(value('Using tools')).toBe('≥ 15s');
    expect(value('Other work')).toBe('—');
  });

  it('writes a lane colour as a swatch beside the label, never on the number', () => {
    const zero = job();
    zero.resources!.tool_time_ms = 0;
    render(<TrajectoryTimeBreakdown jobs={[zero, job({ id: 'missing', resources: null })]} />);

    const tools = term('Using tools').parentElement!;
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
    expect(value('Elapsed')).toBe('2m 46s');
    expect(document.querySelector('[data-live-dot]')).not.toBeNull();
    expect(term('Elapsed').parentElement!.getAttribute('title')).toMatch(
      /Elapsed counts up while a run is going/,
    );
    act(() => {
      vi.advanceTimersByTime(2_000);
    });
    expect(value('Elapsed')).toBe('2m 48s');
    // The running attempt has no remainder yet.
    expect(value('Other work')).toBe('—');
  });

  it('reads the clock afresh when an attempt starts running after the card was drawn', () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
    vi.setSystemTime(Date.parse('2026-08-19T10:00:00.000Z'));
    const finished = job();
    const { rerender } = render(<TrajectoryTimeBreakdown jobs={[finished]} />);
    expect(value('Elapsed')).toBe('1m');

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

    expect(value('Elapsed')).toBe('1m 10s');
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

    expect(value('Elapsed')).toBe('≥ 1m');
    expect(document.querySelector('[data-live-dot]')).toBeNull();
  });
});
