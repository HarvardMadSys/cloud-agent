// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { attemptLog } from '@/test/trajectories';
import { ConversationMetricsProvider } from '../job-detail/conversationMetrics';
import { TrajectoryTimeBreakdown } from './TrajectoryTimeBreakdown';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const job = (fields: Partial<AgentJobApi> = {}): AgentJobApi =>
  jobRow({
    id: 'job-1',
    turn_no: 1,
    state: 'succeeded',
    telemetry_attempt_id: 2,
    duration_ms: 60_000,
    ...fields,
  });

/** An attempt of a minute, of which the sandbox measured 15s of tools. */
const timed = (fields: Partial<AttemptLog> = {}): AttemptLog =>
  attemptLog([], {
    attempt_id: 2,
    job_id: 'job-1',
    duration_ms: 60_000,
    tool_time_ms: 15_000,
    tool_timing_exact: true,
    ...fields,
  });

/** The breakdown of the turns `jobs`, of which the page has read `attempts`. */
const Breakdown = ({ jobs, attempts = [] }: { jobs: AgentJobApi[]; attempts?: AttemptLog[] }) => (
  <ConversationMetricsProvider jobs={jobs} trajectory={withRead(NO_TRAJECTORY, attempts)}>
    <TrajectoryTimeBreakdown />
  </ConversationMetricsProvider>
);
const show = (jobs: AgentJobApi[], attempts?: AttemptLog[]) =>
  render(<Breakdown jobs={jobs} attempts={attempts} />);

function term(label: string): HTMLElement {
  return screen.getByText(label, { selector: 'dt' });
}

function value(label: string): string | null {
  return term(label).parentElement!.querySelector('dd')!.textContent;
}

describe('TrajectoryTimeBreakdown', () => {
  it('sums the attempts, without the time between turns', () => {
    show(
      [job(), job({ id: 'job-2', turn_no: 2 })],
      [timed(), timed({ job_id: 'job-2', turn_no: 2, attempt_id: 3 })],
    );
    expect(value('Elapsed')).toBe('2m');
    expect(value('Using tools')).toBe('30s');
    expect(value('Other work')).toBe('1m 30s');
    expect(screen.getByText('By run and attempt (2)')).toBeInTheDocument();
    const rows = within(screen.getByRole('table')).getAllByRole('row');
    expect(rows.map((row) => [...row.children].map((cell) => cell.textContent))).toEqual([
      ['Run / attempt', 'Elapsed', 'Using tools', 'Other work'],
      ['1 / 1', '1m', '15s', '45s'],
      ['2 / 1', '1m', '15s', '45s'],
    ]);
  });

  it('says its totals to the second, and cuts the attempts, which run details say whole', () => {
    const long = { duration_ms: 6_490_000, tool_time_ms: 6_130_000 };
    show([job()], [timed({ attempt_id: 1, ...long }), timed({ attempt_no: 2, ...long })]);
    expect(value('Elapsed')).toBe('3h 36m 20s');
    expect(value('Using tools')).toBe('3h 24m 20s');
    const row = screen.getByRole('rowheader', { name: '1 / 2' }).parentElement!;
    const cells = within(row).getAllByRole('cell');
    expect(cells.map((cell) => cell.textContent)).toEqual(['1h 48m', '1h 42m', '6m']);
    expect(within(row).getByTitle('1h 48m 10s')).toHaveTextContent('1h 48m');
    expect(within(row).getByTitle('1h 42m 10s')).toHaveTextContent('1h 42m');
  });

  it('includes a retried attempt whose tool time is not known', () => {
    const first = timed({ attempt_id: 1, duration_ms: 30_000, tool_time_ms: null });
    show([job()], [first, timed({ attempt_no: 2 })]);
    expect(value('Elapsed')).toBe('1m 30s');
    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('—');
    const row = screen.getByRole('rowheader', { name: '1 / 1' }).parentElement!;
    expect(within(row).getAllByText('—')).toHaveLength(2);
  });

  it('says on hover what each number counts, and that Context shows the same Elapsed', () => {
    show([job()], [timed()]);
    const tip = (label: string) => term(label).parentElement!.getAttribute('title');
    expect(tip('Elapsed')).toMatch(/^From each run’s start to its end/);
    expect(tip('Elapsed')).toMatch(/The Trajectory, Context and the status line on the composer/);
    expect(tip('Using tools')).toMatch(/^Time tool calls ran, as the sandbox measured them/);
    expect(tip('Other work')).toMatch(/^Elapsed minus the time using tools/);
    expect(screen.queryByText(/overlapping calls once/)).not.toBeInTheDocument();
  });

  it('draws the two parts as shares of one bar under Elapsed', () => {
    show([job()], [timed()]);
    const bar = document.querySelector<HTMLElement>('[data-time-bar]')!;
    const [tools, other] = [...bar.children] as HTMLElement[];
    // 15s of tools and 45s of other work in a minute.
    expect(tools.style.width).toBe('25%');
    expect(other.style.width).toBe('75%');
    expect(bar).toHaveAttribute('aria-hidden', 'true');
  });

  it('draws no bar while a part is unknown', () => {
    show([job()]);
    expect(value('Other work')).toBe('—');
    expect(document.querySelector('[data-time-bar]')).toBeNull();
  });

  it('says on hover that timing was derived from messages', () => {
    show([job()], [timed({ tool_timing_exact: false })]);
    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('45s');
    expect(term('Using tools').parentElement!.getAttribute('title')).toMatch(/timed from messages/);
  });

  it('does not treat absent tool measurements as zero', () => {
    show([job()], [timed({ tool_time_ms: null })]);
    expect(value('Using tools')).toBe('—');
    expect(value('Other work')).toBe('—');
  });

  it('preserves measured zero and rejects an impossible remainder', () => {
    show([job()], [timed({ tool_time_ms: 0 })]);
    expect(value('Using tools')).toBe('0ms');
    expect(value('Other work')).toBe('1m');
    cleanup();
    show([job()], [timed({ tool_time_ms: 70_000 })]);
    expect(value('Other work')).toBe('—');
  });

  it('shows an unavailable state before execution timing arrives', () => {
    show([]);
    expect(screen.getByText('Timing not recorded yet.')).toBeInTheDocument();
  });

  it('keeps a historical turn with missing timing in the coverage of the total', () => {
    const missing = job({
      id: 'missing',
      telemetry_attempt_id: null,
    });
    show([job(), missing], [timed()]);
    expect(value('Elapsed')).toBe('1m');
    expect(value('Using tools')).toBe('15s');
    expect(value('Other work')).toBe('—');
  });

  it('writes a lane tone as a swatch beside the label, never on the number', () => {
    show(
      [job(), job({ id: 'missing' })],
      [timed({ tool_time_ms: 0 }), timed({ job_id: 'missing', tool_time_ms: null })],
    );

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
    });
    show([finished, running]);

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
    const { rerender } = show([finished]);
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
    });
    rerender(<Breakdown jobs={[finished, running]} />);

    expect(value('Elapsed')).toBe('1m 10s');
  });

  it('leaves the tool time of a running attempt out until it ends', () => {
    const running = job({ id: 'job-2', state: 'running', telemetry_attempt_id: 7 });
    show([job(), running], [timed(), timed({ job_id: 'job-2', attempt_id: 7, duration_ms: null })]);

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
    });
    show([job(), running]);

    expect(value('Elapsed')).toBe('1m');
    expect(document.querySelector('[data-live-dot]')).toBeNull();
  });
});
