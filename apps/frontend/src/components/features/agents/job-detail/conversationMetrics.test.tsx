// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentTrajectoryTimings, type AgentJobApi } from '@/lib/api/agents';
import { TrajectoryTimeBreakdown } from '../trajectory/TrajectoryTimeBreakdown';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import type { AgentJob } from '../types';
import {
  ConversationMetricsProvider,
  STEP_COUNT_SETTLE_MS,
  STEP_COUNT_WINDOW_MS,
  useConversationMetrics,
  useStepCount,
  useSteerStep,
} from './conversationMetrics';

vi.mock('@/lib/api/agents', () => ({
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE: 100,
  getAgentTrajectoryTimings: vi.fn(),
}));

/** A tool call, unless `kind` and the record it starts from say otherwise. */
function step(
  key: string,
  diagnostic = false,
  jobId?: string,
  kind: TrajectoryStep['kind'] = 'tool',
  record = 'tool_use',
): TrajectoryStep {
  const sourceEvents = [{ event_type: record }];
  return { key, diagnostic, kind, sourceEvents, ...(jobId ? { jobId } : {}) } as TrajectoryStep;
}

/** Three execution steps and one runtime record, which the trajectory does not list. */
const STEPS = [step('a'), step('b'), step('records', true), step('c')];

function turn(id: string, turnNo: number, durationMs: number): AgentJobApi {
  return {
    id,
    turn_no: turnNo,
    state: 'succeeded',
    revision: 1,
    current_attempt_id: turnNo,
    telemetry_attempt_id: turnNo,
    duration_ms: durationMs,
    attempt_telemetry: [
      {
        attempt_id: turnNo,
        attempt_no: 1,
        duration_ms: durationMs,
        continuity_mode: null,
        context_status: null,
      },
    ],
    resources: null,
  } as AgentJobApi;
}

const SETTLED = { state: 'done', conversationState: 'idle' } as AgentJob;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

describe('useStepCount', () => {
  function Count({
    getSteps,
    live,
    built = null,
  }: {
    getSteps: () => TrajectoryStep[];
    live: boolean;
    built?: TrajectoryStep[] | null;
  }) {
    const tally = useStepCount(getSteps, live, built);
    return <p>{tally === null ? 'not counted' : `${tally.tools} steps`}</p>;
  }

  async function tick(ms = 0) {
    await act(() => vi.advanceTimersByTimeAsync(ms));
  }

  beforeEach(() => {
    vi.useFakeTimers({ now: 0 });
  });

  it('counts the steps the trajectory lists, leaving runtime records out', async () => {
    render(<Count getSteps={() => STEPS} live={false} />);
    expect(screen.getByText('not counted')).toBeInTheDocument();

    await tick();
    expect(screen.getByText('3 steps')).toBeInTheDocument();
  });

  it('counts a running turn once a window, no more and no less, while events keep arriving', async () => {
    const counts: number[] = [];
    let steps = [step('a')];
    const getter = () => {
      const current = steps;
      return () => {
        counts.push(Date.now());
        return current;
      };
    };
    const { rerender } = render(<Count getSteps={getter()} live />);
    for (let at = 500; at <= 60_000; at += 500) {
      await tick(500);
      steps = [...steps, step(`s${at}`)];
      rerender(<Count getSteps={getter()} live />);
    }

    // Throttled, not debounced.
    expect(counts).toEqual([
      STEP_COUNT_SETTLE_MS,
      STEP_COUNT_SETTLE_MS + STEP_COUNT_WINDOW_MS,
      STEP_COUNT_SETTLE_MS + 2 * STEP_COUNT_WINDOW_MS,
      STEP_COUNT_SETTLE_MS + 3 * STEP_COUNT_WINDOW_MS,
    ]);
    // Each count reads the newest steps, not the ones that asked for it: the
    // last, at 47 s, sees the step and the 93 that arrived until 46.5 s.
    expect(screen.getByText('94 steps')).toBeInTheDocument();
  });

  it('counts the final steps the moment the turn ends, without waiting for the window', async () => {
    const { rerender } = render(<Count getSteps={() => [step('a')]} live />);
    await tick(STEP_COUNT_SETTLE_MS);
    expect(screen.getByText('1 steps')).toBeInTheDocument();

    rerender(<Count getSteps={() => STEPS} live />);
    await tick(1_000);
    expect(screen.getByText('1 steps')).toBeInTheDocument();

    rerender(<Count getSteps={() => STEPS} live={false} />);
    await tick();
    expect(screen.getByText('3 steps')).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('counts steps the page has built as they change, while a turn runs', async () => {
    const getSteps = vi.fn(() => STEPS);
    const { rerender } = render(<Count getSteps={getSteps} live built={[step('a')]} />);
    expect(screen.getByText('1 steps')).toBeInTheDocument();

    rerender(<Count getSteps={getSteps} live built={STEPS} />);
    expect(screen.getByText('3 steps')).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
    expect(getSteps).not.toHaveBeenCalled();

    rerender(<Count getSteps={getSteps} live />);
    await tick(STEP_COUNT_SETTLE_MS);
    expect(screen.getByText('3 steps')).toBeInTheDocument();
    expect(getSteps).not.toHaveBeenCalled();
    await tick(STEP_COUNT_WINDOW_MS);
    expect(getSteps).toHaveBeenCalledTimes(1);
  });

  it('leaves no timer behind on unmount', async () => {
    const getSteps = vi.fn(() => STEPS);
    const { unmount } = render(<Count getSteps={getSteps} live />);
    unmount();

    expect(vi.getTimerCount()).toBe(0);
    await tick(10 * STEP_COUNT_WINDOW_MS);
    expect(getSteps).not.toHaveBeenCalled();
  });
});

describe('ConversationMetricsProvider', () => {
  function Line() {
    const metrics = useConversationMetrics();
    return (
      <p>{metrics ? `${metrics.elapsed ?? 'no time'} | ${metrics.toolCalls ?? '-'}` : 'none'}</p>
    );
  }

  it('gives nothing outside a conversation page', () => {
    render(<Line />);
    expect(screen.getByText('none')).toBeInTheDocument();
  });

  it('gives the elapsed time the trajectory writes, and the tool calls it lists', async () => {
    const jobs = [turn('job-1', 1, 100_000), turn('job-2', 2, 124_000)];
    vi.mocked(getAgentTrajectoryTimings).mockResolvedValue({
      jobs: jobs.map((job) => ({
        job_id: job.id,
        attempts: [
          {
            ...job.attempt_telemetry[0],
            tool_time_ms: 1_000,
            tool_calls_truncated: false,
            tool_timing_exact: true,
          },
        ],
      })),
    });

    render(
      <ConversationMetricsProvider job={SETTLED} jobs={jobs} getSteps={() => STEPS}>
        <Line />
        <TrajectoryTimeBreakdown jobs={jobs} />
      </ConversationMetricsProvider>,
    );

    expect(await screen.findByText('3m 44s | 3')).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getByText('Elapsed', { selector: 'dt' }).parentElement!.querySelector('dd'),
      ).toHaveTextContent('3m 44s'),
    );
  });

  it('counts as tool calls only the listed steps that start from a call record', async () => {
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));
    const steps = [
      step('prompt', false, undefined, 'user', 'input'),
      step('thinking', false, undefined, 'assistant', 'thinking'),
      step('call'),
      // On the Tools lane too, but no call: a Codex diff, and a result whose call was not stored.
      step('diff', false, undefined, 'event', 'diff'),
      step('result', false, undefined, 'tool', 'tool_result'),
      step('answer', false, undefined, 'assistant', 'message'),
      step('records', true),
    ];

    render(
      <ConversationMetricsProvider
        job={SETTLED}
        jobs={[turn('job-1', 1, 12_000)]}
        getSteps={() => steps}
      >
        <Line />
      </ConversationMetricsProvider>,
    );

    expect(await screen.findByText('12s | 1')).toBeInTheDocument();
  });

  it('reads the turns’ timing once for the line and the trajectory’s time breakdown', async () => {
    const jobs = [turn('job-1', 1, 100_000), turn('job-2', 2, 124_000)];
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));

    render(
      <ConversationMetricsProvider job={SETTLED} jobs={jobs} getSteps={() => STEPS}>
        <Line />
        <TrajectoryTimeBreakdown jobs={jobs} />
      </ConversationMetricsProvider>,
    );

    expect(await screen.findByText('3m 44s | 3')).toBeInTheDocument();
    expect(
      screen.getByText('Elapsed', { selector: 'dt' }).parentElement!.querySelector('dd'),
    ).toHaveTextContent('3m 44s');
    expect(getAgentTrajectoryTimings).toHaveBeenCalledTimes(1);
  });

  it('says what the elapsed time leaves out while the steps hold a turn that is not loaded', async () => {
    // The page loaded the newest turn's row; the events, and so the steps,
    // cover the whole conversation.
    const older = turn('job-1', 1, 100_000);
    const newest = turn('job-2', 2, 124_000);
    const steps = [step('a', false, 'job-1'), step('b', false, 'job-2'), step('c', false, 'job-2')];
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));
    const view = (jobs: AgentJobApi[]) => (
      <ConversationMetricsProvider job={SETTLED} jobs={jobs} getSteps={() => steps}>
        <Line />
        <TrajectoryTimeBreakdown jobs={jobs} />
      </ConversationMetricsProvider>
    );

    const { rerender } = render(view([newest]));

    expect(await screen.findByText('2m 4s | 3')).toBeInTheDocument();
    const recorded = () =>
      screen.getByText('Elapsed', { selector: 'dt' }).parentElement!.querySelector('dd');
    expect(recorded()).toHaveTextContent('2m 4s');
    expect(recorded()!.parentElement!.getAttribute('title')).toMatch(
      /leaves out runs that are not loaded/,
    );

    rerender(view([older, newest]));
    expect(await screen.findByText('3m 44s | 3')).toBeInTheDocument();
    expect(recorded()).toHaveTextContent(/^3m 44s$/);
  });

  it('sums the turns that have an elapsed time while one has none yet', async () => {
    const running = { ...turn('job-2', 2, 0), state: 'running', duration_ms: null };
    running.attempt_telemetry = [{ ...running.attempt_telemetry[0], duration_ms: null }];
    const jobs = [turn('job-1', 1, 180_000), running as AgentJobApi];
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));

    render(
      <ConversationMetricsProvider
        job={{ state: 'running', conversationState: 'running' } as AgentJob}
        jobs={jobs}
        getSteps={() => STEPS}
      >
        <Line />
      </ConversationMetricsProvider>,
    );

    expect(await screen.findByText(/^3m \| /)).toBeInTheDocument();
  });

  it('keeps the time of earlier turns, whose rows do not say it, while a new turn is read', async () => {
    // A conversation lists its turns by rows that name no attempt; only the shown turn's row does.
    const listed = (id: string, turnNo: number): AgentJobApi => ({
      ...turn(id, turnNo, 0),
      telemetry_attempt_id: null,
      duration_ms: null,
      attempt_telemetry: [],
    });
    const attempt = { attempt_id: 1, attempt_no: 1, duration_ms: 60_000 };
    vi.mocked(getAgentTrajectoryTimings)
      .mockResolvedValueOnce({ jobs: [{ job_id: 'job-1', attempts: [attempt] }] } as never)
      .mockReturnValue(new Promise(() => {}));
    const page = (jobs: AgentJobApi[]) => (
      <ConversationMetricsProvider job={SETTLED} jobs={jobs} getSteps={() => STEPS}>
        <Line />
      </ConversationMetricsProvider>
    );
    const { rerender } = render(page([listed('job-1', 1)]));
    expect(await screen.findByText('1m | 3')).toBeInTheDocument();

    rerender(page([listed('job-1', 1), turn('job-2', 2, 5_000)]));
    expect(screen.getByText('1m 5s | 3')).toBeInTheDocument();
    // The next turn takes the page before the second one's time was read.
    rerender(page([listed('job-1', 1), listed('job-2', 2), turn('job-3', 3, 1_000)]));
    expect(screen.getByText('1m 6s | 3')).toBeInTheDocument();
  });

  it('counts a running turn up each second from its recorded start, as Elapsed does', async () => {
    vi.useFakeTimers({ now: Date.parse('2026-10-17T00:01:30.400Z'), shouldAdvanceTime: false });
    const running = {
      ...turn('job-2', 2, 0),
      state: 'running',
      duration_ms: null,
      finished_at: null,
      started_at: '2026-10-17T00:00:00Z',
    };
    running.attempt_telemetry = [{ ...running.attempt_telemetry[0], duration_ms: null }];
    const jobs = [turn('job-1', 1, 100_000), running as AgentJobApi];
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));

    render(
      <ConversationMetricsProvider
        job={{ state: 'running', conversationState: 'running' } as AgentJob}
        jobs={jobs}
        getSteps={() => STEPS}
      >
        <Line />
        <TrajectoryTimeBreakdown jobs={jobs} />
      </ConversationMetricsProvider>,
    );
    const recorded = () =>
      screen.getByText('Elapsed', { selector: 'dt' }).parentElement!.querySelector('dd');

    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText(/^3m 10s \| /)).toBeInTheDocument();
    expect(recorded()).toHaveTextContent(/^3m 10s/);

    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(screen.getByText(/^3m 12s \| /)).toBeInTheDocument();
    expect(recorded()).toHaveTextContent(/^3m 12s/);
    expect(getAgentTrajectoryTimings).toHaveBeenCalledTimes(1);
  });

  it('counts a turn that starts long after the page was drawn from the time it starts', async () => {
    vi.useFakeTimers({ now: Date.parse('2026-10-17T00:00:00Z'), shouldAdvanceTime: false });
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));
    const finished = turn('job-1', 1, 100_000);
    const page = (jobs: AgentJobApi[]) => (
      <ConversationMetricsProvider job={SETTLED} jobs={jobs} getSteps={() => STEPS}>
        <Line />
        <TrajectoryTimeBreakdown jobs={jobs} />
      </ConversationMetricsProvider>
    );
    const { rerender } = render(page([finished]));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText(/^1m 40s \| /)).toBeInTheDocument();

    // An hour later, with nothing running in between to tick the clock, a new
    // turn has been going for ten seconds.
    vi.setSystemTime(Date.parse('2026-10-17T01:00:00Z'));
    const running = {
      ...turn('job-2', 2, 0),
      state: 'running',
      duration_ms: null,
      finished_at: null,
      started_at: '2026-10-17T00:59:50Z',
    };
    running.attempt_telemetry = [{ ...running.attempt_telemetry[0], duration_ms: null }];
    rerender(page([finished, running as AgentJobApi]));
    await act(() => vi.advanceTimersByTimeAsync(0));

    expect(screen.getByText(/^1m 50s \| /)).toBeInTheDocument();
    expect(
      screen.getByText('Elapsed', { selector: 'dt' }).parentElement!.querySelector('dd'),
    ).toHaveTextContent(/^1m 50s/);
  });
});

describe('useSteerStep', () => {
  function Steers() {
    const placed = useSteerStep(4);
    const first = useSteerStep(9);
    const unlisted = useSteerStep(12);
    const newer = useSteerStep(20);
    const unnamed = useSteerStep(undefined);
    return <p>{[placed, first, unlisted, newer, unnamed].map(String).join(' ')}</p>;
  }

  const steer = (anchorEventId: number, duringStep: number | null, diagnostic = false) =>
    ({
      ...step(`steer:${anchorEventId}`, diagnostic, undefined, 'user', 'user_message'),
      anchorEventId,
      steer: { duringStep },
    }) as TrajectoryStep;

  it('knows no step outside a conversation page, and waits for none', () => {
    render(<Steers />);
    expect(screen.getByText('null null null null null')).toBeInTheDocument();
  });

  it('gives the step each listed message sent into a turn arrived during, once counted', async () => {
    const call = { ...step('call'), anchorEventId: 3 } as TrajectoryStep;
    const steps = [call, steer(4, 1), steer(9, null), steer(12, 1, true)];
    render(
      <ConversationMetricsProvider job={SETTLED} jobs={[]} getSteps={() => steps}>
        <Steers />
      </ConversationMetricsProvider>,
    );

    expect(screen.getByText('undefined undefined undefined undefined null')).toBeInTheDocument();
    // Counted: a record newer than every counted step is still to be read; an
    // older one that is no listed steer never will be.
    expect(await screen.findByText('1 null null undefined null')).toBeInTheDocument();
  });
});
