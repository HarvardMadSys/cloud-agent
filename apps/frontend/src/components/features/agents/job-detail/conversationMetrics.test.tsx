// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, happened, ownerMessage, text } from '@/test/trajectories';
import { TrajectoryTimeBreakdown } from '../trajectory/TrajectoryTimeBreakdown';
import { createStepsReader } from '../trajectory/trajectorySteps';
import {
  ConversationMetricsProvider,
  useConversationMetrics,
  useSteerStep,
} from './conversationMetrics';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const CALL = call('Bash', { command: 'make' }, 'made');

/** The row of a turn whose only attempt has the turn's number as its id. */
function turn(turnNo: number, fields: Partial<AgentJobApi> = {}): AgentJobApi {
  return jobRow({
    id: `job-${turnNo}`,
    turn_no: turnNo,
    state: 'succeeded',
    current_attempt_id: turnNo,
    telemetry_attempt_id: turnNo,
    ...fields,
  });
}

/** That attempt, which took `duration_ms`. */
const ran = (turnNo: number, duration_ms: number | null, fields: Partial<AttemptLog> = {}) =>
  attemptLog([CALL], {
    attempt_id: turnNo,
    job_id: `job-${turnNo}`,
    turn_no: turnNo,
    duration_ms,
    ...fields,
  });

describe('ConversationMetricsProvider', () => {
  function Line() {
    const metrics = useConversationMetrics();
    return <p>{metrics ? `${metrics.elapsed ?? 'no time'} | ${metrics.toolCalls}` : 'none'}</p>;
  }

  /** The line and the trajectory's time breakdown of the turns `jobs`. */
  const page = (jobs: AgentJobApi[], attempts: AttemptLog[]) => (
    <ConversationMetricsProvider
      jobs={jobs}
      trajectory={withRead(NO_TRAJECTORY, attempts)}
      getSteps={() => []}
    >
      <Line />
      <TrajectoryTimeBreakdown />
    </ConversationMetricsProvider>
  );
  const elapsed = () =>
    screen.getByText('Elapsed', { selector: 'dt' }).parentElement!.querySelector('dd')!;

  it('gives nothing outside a conversation page', () => {
    render(<Line />);
    expect(screen.getByText('none')).toBeInTheDocument();
  });

  it('gives the elapsed time that the trajectory writes, and its tool calls', () => {
    render(page([turn(1), turn(2)], [ran(1, 100_000), ran(2, 124_000)]));

    expect(screen.getByText('3m 44s | 2')).toBeInTheDocument();
    expect(elapsed()).toHaveTextContent('3m 44s');
  });

  it('counts the calls of subagents, and nothing that is no call', () => {
    const spans = [
      text('I will look.'),
      CALL,
      { ...CALL, agent: 2 },
      happened('diff'),
      happened('tool_result'),
    ];
    render(page([turn(1)], [{ ...ran(1, 12_000), spans: attemptLog(spans).spans }]));

    expect(screen.getByText('12s | 2')).toBeInTheDocument();
  });

  it('counts a call as soon as it begins', () => {
    const running = turn(1, { state: 'running' });
    const of = (...spans: Parameters<typeof attemptLog>[0] & object) =>
      page([running], [{ ...ran(1, null, { status: 'running' }), spans: attemptLog(spans).spans }]);
    const { rerender } = render(of(CALL));
    expect(screen.getByText('no time | 1')).toBeInTheDocument();
    rerender(of(CALL, { ...CALL, state: 'open' }));
    expect(screen.getByText('no time | 2')).toBeInTheDocument();
  });

  it('says what the elapsed time leaves out while the trajectory holds a turn that is not loaded', () => {
    // The page loaded the newest turn's row; its trajectory covers the whole conversation.
    const attempts = [ran(1, 100_000), ran(2, 124_000)];
    const { rerender } = render(page([turn(2)], attempts));

    expect(screen.getByText('2m 4s | 2')).toBeInTheDocument();
    expect(elapsed()).toHaveTextContent('2m 4s');
    expect(elapsed().parentElement!.getAttribute('title')).toMatch(
      /leaves out runs that are not loaded/,
    );

    rerender(page([turn(1), turn(2)], attempts));
    expect(screen.getByText('3m 44s | 2')).toBeInTheDocument();
    expect(elapsed()).toHaveTextContent(/^3m 44s$/);
  });

  it('sums the turns that have an elapsed time while one has none yet', () => {
    const jobs = [turn(1), turn(2, { state: 'running' })];
    render(page(jobs, [ran(1, 180_000), ran(2, null, { status: 'running' })]));

    expect(screen.getByText('3m | 2')).toBeInTheDocument();
  });

  it('has the time of the turn’s row until its trajectory is read', () => {
    render(page([turn(1, { duration_ms: 60_000 })], []));
    expect(screen.getByText('1m | 0')).toBeInTheDocument();
  });

  it('counts a running turn up each second from its recorded start, as Elapsed does', async () => {
    vi.useFakeTimers({ now: Date.parse('2026-10-17T00:01:30.400Z') });
    const jobs = [turn(1), turn(2, { state: 'running', started_at: '2026-10-17T00:00:00Z' })];
    render(page(jobs, [ran(1, 100_000), ran(2, null, { status: 'running' })]));

    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText('3m 10s | 2')).toBeInTheDocument();
    expect(elapsed()).toHaveTextContent(/^3m 10s/);

    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(screen.getByText('3m 12s | 2')).toBeInTheDocument();
    expect(elapsed()).toHaveTextContent(/^3m 12s/);
  });

  it('counts a turn that starts long after the page was drawn from the time it starts', async () => {
    vi.useFakeTimers({ now: Date.parse('2026-10-17T00:00:00Z') });
    const { rerender } = render(page([turn(1)], [ran(1, 100_000)]));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText('1m 40s | 1')).toBeInTheDocument();

    // An hour later, with nothing running in between to tick the clock, a new
    // turn has been going for ten seconds.
    vi.setSystemTime(Date.parse('2026-10-17T01:00:00Z'));
    const running = turn(2, { state: 'running', started_at: '2026-10-17T00:59:50Z' });
    rerender(page([turn(1), running], [ran(1, 100_000), ran(2, null, { status: 'running' })]));
    await act(() => vi.advanceTimersByTimeAsync(0));

    expect(screen.getByText('1m 50s | 2')).toBeInTheDocument();
    expect(elapsed()).toHaveTextContent(/^1m 50s/);
  });
});

describe('useSteerStep', () => {
  function Steers() {
    const steps = [useSteerStep('1:1'), useSteerStep('1:3'), useSteerStep('1:9')];
    return <p>{[...steps, useSteerStep(undefined)].map(String).join(' ')}</p>;
  }

  it('knows no step outside a conversation page', () => {
    render(<Steers />);
    expect(screen.getByText('null null null null')).toBeInTheDocument();
  });

  it('gives the step that a message sent into a turn arrived during', () => {
    // The turn has no prompt here, so its one call is step 2, after the first message.
    const log = attemptLog([ownerMessage('Wait'), CALL, ownerMessage('Also lint')]);
    const steps = createStepsReader()(withRead(NO_TRAJECTORY, [log]), []);
    render(
      <ConversationMetricsProvider jobs={[]} trajectory={NO_TRAJECTORY} getSteps={() => steps}>
        <Steers />
      </ConversationMetricsProvider>,
    );
    expect(screen.getByText('null 2 null null')).toBeInTheDocument();
  });
});
