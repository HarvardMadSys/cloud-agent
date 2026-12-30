// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentJobApi } from '@/lib/api/agents';
import type { Trajectory } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { threadTiming } from '@/test/threadContext';
import { attemptLog } from '@/test/trajectories';
import { ConversationMetricsProvider } from '../../job-detail/conversationMetrics';
import { TimingStats } from './TimingStats';

// The Start-up and wrap-up slice shows only when every turn is loaded, every attempt ended with its
// length and Elapsed is longer than the spans; ContextDashboard.test.tsx covers that case.

/** Two executions whose recorded spans add up to 10s, 4s of it tool runs. */
const TIMING = threadTiming({
  active_ms: 10_000,
  totals: { reasoning: 0, text: 0, toolarg: 0, tools: 4000, unsplit: 6000 },
  executions: 2,
  tool_calls: 3,
  segments: [
    { kind: 'unsplit', start_ms: 0, end_ms: 6000 },
    { kind: 'tools', start_ms: 6000, end_ms: 10_000 },
  ],
});

/** Two finished turns of `ms` each, as their rows record them. */
function turns(ms: number): AgentJobApi[] {
  return [1, 2].map((turn) =>
    jobRow({
      id: `job-${turn}`,
      turn_no: turn,
      state: 'succeeded',
      revision: 1,
      current_attempt_id: turn,
      telemetry_attempt_id: turn,
      duration_ms: ms,
    }),
  );
}

/** A turn the page has not loaded the row of. */
const OLDER_TURN: Trajectory = new Map([['job-0', [attemptLog([], { job_id: 'job-0' })]]]);

function show(jobs: AgentJobApi[], trajectory = NO_TRAJECTORY) {
  render(
    <LocaleProvider>
      <ConversationMetricsProvider jobs={jobs} trajectory={trajectory}>
        <TimingStats timing={TIMING} loading={false} />
      </ConversationMetricsProvider>
    </LocaleProvider>,
  );
}

const centre = () => screen.getByText('elapsed').closest('[title]')!;

afterEach(cleanup);

describe('Timing stats bar', () => {
  it('draws no start-up and wrap-up while a turn is not loaded, and says what the centre leaves out', async () => {
    show(turns(6_000), OLDER_TURN);
    expect(await screen.findByText('12s')).toBeInTheDocument();
    expect(centre()).toHaveTextContent('12s');
    await waitFor(() =>
      expect(centre()).toHaveAttribute('title', expect.stringMatching(/leaves out runs/)),
    );
    fireEvent.click(screen.getByRole('button', { name: 'About Timing stats' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/leaves out runs/);
    expect(screen.queryByText('Start-up and wrap-up')).not.toBeInTheDocument();
    expect(screen.getByText('Tool runs').closest('li')).toHaveTextContent('40%');
  });

  it('says why the centre has no time, not that a total leaves runs out', async () => {
    const untimed = turns(6_000).map((job) => ({ ...job, duration_ms: null }));
    show(untimed, OLDER_TURN);
    await waitFor(() => expect(centre()).toHaveTextContent('—'));
    expect(centre().getAttribute('title')).toMatch(/Not available: no loaded run has a recorded/);
    expect(centre().getAttribute('title')).not.toMatch(/leaves out runs/);
  });

  it('draws no start-up and wrap-up when the spans are not shorter than Elapsed', async () => {
    show(turns(4_000));
    expect(await screen.findByText('8s')).toBeInTheDocument();
    expect(centre()).toHaveTextContent('8s');
    expect(screen.queryByText('Start-up and wrap-up')).not.toBeInTheDocument();
    expect(screen.getByText('Tool runs').closest('li')).toHaveTextContent('40%');
  });

  it('draws start-up and wrap-up when every turn is loaded and Elapsed is longer', async () => {
    show(turns(6_000));
    expect(await screen.findByText('Start-up and wrap-up')).toBeInTheDocument();
    expect(centre()).toHaveTextContent('12s');
    expect(centre()).not.toHaveAttribute('title', expect.stringMatching(/leaves out runs/));
  });

  it('says the seconds of an hour and more in its text: Elapsed in About, each part in its row', async () => {
    show(turns(3_245_000));
    expect(await screen.findByText('Start-up and wrap-up')).toBeInTheDocument();
    expect(centre()).toHaveTextContent('1h 48m');
    expect(centre()).not.toHaveTextContent('10s');
    expect(screen.getByText('Start-up and wrap-up').closest('li')).toHaveTextContent('1h 48m');
    fireEvent.click(screen.getByRole('button', { name: 'About Timing stats' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('1h 48m 10s · From each run’s start');
  });
});
