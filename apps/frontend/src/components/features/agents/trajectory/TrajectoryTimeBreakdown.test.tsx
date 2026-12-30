// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentTrajectoryTimings,
  type AgentJobApi,
  type AgentTrajectoryAttemptTimingApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { attemptSummary } from '@/test/agentJobs';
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
    attempt_telemetry: [attemptSummary(2, { duration_ms: 60_000 })],
    ...overrides,
  } as AgentJobApi;
}

/** An attempt of a minute, of which the sandbox measured 15s of tools. */
const timed = (
  attemptId = 2,
  fields: Partial<AgentTrajectoryAttemptTimingApi> = {},
): AgentTrajectoryAttemptTimingApi => ({
  ...attemptSummary(attemptId, { duration_ms: 60_000 }),
  status: 'finished',
  tool_time_ms: 15_000,
  tool_timing_exact: true,
  whole: true,
  ...fields,
});

/** Draws `jobs` with the timings read of each: `attempts`, or the attempt its row names. */
async function show(
  jobs: AgentJobApi[],
  attempts: Record<string, AgentTrajectoryAttemptTimingApi[]> = {},
) {
  vi.mocked(getAgentTrajectoryTimings).mockImplementation(async (ids) => ({
    jobs: ids.map((job_id) => ({ job_id, attempts: attempts[job_id] ?? [timed()] })),
  }));
  render(<TrajectoryTimeBreakdown jobs={jobs} />);
  await act(async () => {});
}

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
      }),
    );
    const attempts = (index: number) =>
      [1, 2, 3].map((attempt_no) =>
        timed(index * 3 + attempt_no, { attempt_no, duration_ms: 1_000, tool_time_ms: 100 }),
      );
    await show(jobs, Object.fromEntries(jobs.map(({ id }, index) => [id, attempts(index)])));

    expect(value('Elapsed')).toBe('5m');
    expect(value('Using tools')).toBe('30s');
    expect(value('Other work')).toBe('4m 30s');
    expect(getAgentTrajectoryTimings).toHaveBeenCalledOnce();
    expect(getAgentTrajectoryTimings).toHaveBeenCalledWith(
      jobs.map((item) => item.id),
      expect.any(AbortSignal),
    );
  });

  it('uses the recorded union of overlapping calls and excludes gaps between turns', async () => {
    await show([job(), job({ id: 'job-2', turn_no: 2 })]);
    expect(value('Elapsed')).toBe('2m');
    expect(value('Using tools')).toBe('30s');
    expect(value('Other work')).toBe('1m 30s');
    expect(screen.getByText('By run and attempt (2)')).toBeInTheDocument();
    expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(3);
  });

  it('includes a retried attempt whose tool time is not known', async () => {
    const first = timed(1, { attempt_no: 0, duration_ms: 30_000, tool_time_ms: null });
    await show([job()], { 'job-1': [first, timed()] });
    expect(value('Elapsed')).toBe('1m 30s');
    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('—');
    const row = screen.getByRole('rowheader', { name: '1 / 0' }).parentElement!;
    expect(within(row).getAllByText('—')).toHaveLength(2);
  });

  it('says on hover what each number counts, and that Context shows the same Elapsed', async () => {
    await show([job()]);
    const tip = (label: string) => term(label).parentElement!.getAttribute('title');
    expect(tip('Elapsed')).toMatch(/^From each run’s start to its end/);
    expect(tip('Elapsed')).toMatch(/The Trajectory, Context and the status line on the composer/);
    expect(tip('Using tools')).toMatch(/Context’s Tool runs times the same calls/);
    expect(tip('Other work')).toMatch(/^Elapsed minus the time using tools/);
    expect(screen.queryByText(/overlapping calls once/)).not.toBeInTheDocument();
  });

  it('draws the two parts as shares of one bar under Elapsed', async () => {
    await show([job()]);
    const bar = document.querySelector<HTMLElement>('[data-time-bar]')!;
    const [tools, other] = [...bar.children] as HTMLElement[];
    // 15s of tools and 45s of other work in a minute.
    expect(tools.style.width).toBe('25%');
    expect(other.style.width).toBe('75%');
    expect(bar).toHaveAttribute('aria-hidden', 'true');
  });

  it('draws no bar while a part is unknown', () => {
    render(<TrajectoryTimeBreakdown jobs={[job()]} />);
    expect(value('Other work')).toBe('—');
    expect(document.querySelector('[data-time-bar]')).toBeNull();
  });

  it('says on hover that timing was derived from messages', async () => {
    await show([job()], { 'job-1': [timed(2, { tool_timing_exact: false })] });
    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('45s');
    expect(term('Using tools').parentElement!.getAttribute('title')).toMatch(/timed from messages/);
  });

  it('does not treat absent tool measurements as zero', async () => {
    await show([job()], { 'job-1': [timed(2, { tool_time_ms: null })] });
    expect(value('Using tools')).toBe('—');
    expect(value('Other work')).toBe('—');
  });

  it('preserves measured zero and rejects an impossible remainder', async () => {
    await show([job()], { 'job-1': [timed(2, { tool_time_ms: 0 })] });
    expect(value('Using tools')).toBe('0ms');
    expect(value('Other work')).toBe('1m');
    cleanup();
    await show([job()], { 'job-1': [timed(2, { tool_time_ms: 70_000 })] });
    expect(value('Other work')).toBe('—');
  });

  it('shows an unavailable state before execution timing arrives', () => {
    render(<TrajectoryTimeBreakdown jobs={[]} />);
    expect(screen.getByText('Timing not recorded yet.')).toBeInTheDocument();
  });

  it('keeps a historical turn with missing timing in the coverage of the total', async () => {
    const missing = job({
      id: 'missing',
      state: 'succeeded',
      attempt_telemetry: [],
      telemetry_attempt_id: null,
    });
    await show([job(), missing], { missing: [] });
    expect(getAgentTrajectoryTimings).toHaveBeenCalledWith(
      ['job-1', 'missing'],
      expect.any(AbortSignal),
    );
    expect(value('Elapsed')).toBe('1m');
    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('—');
  });

  it('writes a lane tone as a swatch beside the label, never on the number', async () => {
    await show([job(), job({ id: 'missing' })], {
      'job-1': [timed(2, { tool_time_ms: 0 })],
      missing: [timed(2, { tool_time_ms: null })],
    });

    const tools = term('Using tools').parentElement!;
    // A floor of no tool time is not a warning.
    expect(within(tools).getByText('0ms')).not.toHaveClass('text-status-warning');
    expect(within(tools).getByText('0ms').className).not.toMatch(/warning|context|hue/);
    expect(tools.querySelector('dt span.bg-context-tool-results')).not.toBeNull();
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
      attempt_telemetry: [attemptSummary(7)],
    });
    render(<TrajectoryTimeBreakdown jobs={[finished, running]} />);

    expect(value('Elapsed')).toBe('2m 46s');
    expect(document.querySelector('[data-live-dot]')).not.toBeNull();
    expect(term('Elapsed').parentElement!.getAttribute('title')).toMatch(
      /Elapsed counts up while a run is going/,
    );
    act(() => {
      vi.advanceTimersByTime(2_000);
    });
    expect(value('Elapsed')).toBe('2m 48s');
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
      attempt_telemetry: [attemptSummary(7)],
    });
    rerender(<TrajectoryTimeBreakdown jobs={[finished, running]} />);

    expect(value('Elapsed')).toBe('1m 10s');
  });

  it('leaves the tool time of a running attempt out until it ends', async () => {
    const running = job({ id: 'job-2', state: 'running', telemetry_attempt_id: 7 });
    await show([job(), running], { 'job-2': [timed(7, { duration_ms: null })] });

    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('—');
    expect(term('Using tools').parentElement!.getAttribute('title')).toMatch(/leaves out/);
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
      attempt_telemetry: [attemptSummary(7)],
    });
    render(<TrajectoryTimeBreakdown jobs={[job(), running]} />);

    expect(value('Elapsed')).toBe('1m');
    expect(document.querySelector('[data-live-dot]')).toBeNull();
  });
});
