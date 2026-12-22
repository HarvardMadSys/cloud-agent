// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentTrajectoryTimings,
  type AgentJobApi,
  type ThreadTimingApi,
} from '@/lib/api/agents';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';
import { ConversationMetricsProvider } from '../../job-detail/conversationMetrics';
import type { TrajectoryStep } from '../../trajectory/trajectorySteps';
import { TimingStats } from './TimingStats';

// The ring adds a Start-up and wrap-up slice, the part of Elapsed outside the
// recorded spans, only when that part is known: every turn loaded, every
// attempt ended with its length, and Elapsed longer than the spans. Otherwise
// the ring is the spans alone and claims no total; ContextDashboard.test.tsx
// covers the case where it does add up.

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentTrajectoryTimings: vi.fn(),
}));

/** Two executions whose recorded spans add up to 10s, 4s of it tool runs. */
const TIMING: ThreadTimingApi = {
  active_ms: 10_000,
  totals: { reasoning: 0, text: 0, toolarg: 0, tools: 4000, unsplit: 6000 },
  executions: 2,
  tool_calls: 3,
  tool_calls_unpaired: 0,
  blocks: {},
  segments: [
    { kind: 'unsplit', start_ms: 0, end_ms: 6000 },
    { kind: 'tools', start_ms: 6000, end_ms: 10_000 },
  ],
  segments_merged: false,
};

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
      attempt_telemetry: [
        {
          attempt_id: turn,
          attempt_no: 1,
          duration_ms: ms,
          continuity_mode: null,
          context_status: null,
        },
      ],
    }),
  );
}

/** A tool call of a turn the page has not loaded the row of. */
const OLDER_TURN_STEP = {
  key: 'older',
  diagnostic: false,
  kind: 'tool',
  jobId: 'job-0',
  sourceEvents: [{ event_type: 'tool_use' }],
} as unknown as TrajectoryStep;

function show(jobs: AgentJobApi[], steps: TrajectoryStep[] = []) {
  render(
    <LocaleProvider>
      <ConversationMetricsProvider
        job={{ state: 'done', conversationState: 'idle' }}
        jobs={jobs}
        getSteps={() => steps}
      >
        <TimingStats timing={TIMING} loading={false} />
      </ConversationMetricsProvider>
    </LocaleProvider>,
  );
}

const centre = () => screen.getByText('elapsed').closest('[title]')!;

beforeEach(() => {
  // The turn rows carry their own timing; the compact read is not served.
  vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(
    new APIError('UNKNOWN_ERROR', 'Not found', 405),
  );
});

afterEach(cleanup);

describe('Timing stats ring', () => {
  it('draws no start-up and wrap-up while a turn is not loaded, and says what the centre leaves out', async () => {
    show(turns(6_000), [OLDER_TURN_STEP]);
    expect(await screen.findByText('12s')).toBeInTheDocument();
    expect(centre()).toHaveTextContent('12s');
    await waitFor(() =>
      expect(centre()).toHaveAttribute('title', expect.stringMatching(/leaves out runs/)),
    );
    // The card's notes say it too, for a reader with no mouse.
    fireEvent.click(screen.getByRole('button', { name: 'About Timing stats' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/leaves out runs/);
    expect(screen.queryByText('Start-up and wrap-up')).not.toBeInTheDocument();
    // The shares are of the spans alone.
    expect(screen.getByText('Tool runs').closest('li')).toHaveTextContent('40%');
  });

  it('says why the centre has no time, not that a total leaves runs out', async () => {
    const untimed = turns(6_000).map((job) => ({
      ...job,
      duration_ms: null,
      attempt_telemetry: job.attempt_telemetry!.map((row) => ({ ...row, duration_ms: null })),
    }));
    show(untimed, [OLDER_TURN_STEP]);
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
});
