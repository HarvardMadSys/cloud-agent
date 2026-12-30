// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentTrajectoryTimings,
  type AgentJobApi,
  type AgentTrajectoryJobTimingApi,
} from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { EventList } from '../conversation/ChatMessages';
import type { AgentEvent } from '../types';
import { ConversationMetricsProvider } from './conversationMetrics';

vi.mock('@/lib/api/agents', async (original) => ({
  ...(await original<typeof import('@/lib/api/agents')>()),
  getAgentTrajectoryTimings: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const at = (seconds: number) => new Date(Date.parse('2026-12-19T10:00:00Z') + seconds * 1000);

/** A turn as a conversation lists it: its row says no start. */
const stored = (id: string, turn_no: number): AgentJobApi =>
  jobRow({ id, turn_no, state: 'succeeded', started_at: null, attempt_telemetry: [] });

function timing(job_id: string, claims: number[]): AgentTrajectoryJobTimingApi {
  return {
    job_id,
    attempts: claims.map((claim, index) => ({
      attempt_id: index + 1,
      attempt_no: index + 1,
      status: 'finished',
      continuity_mode: null,
      context_status: null,
      started_at: at(claim).toISOString(),
      duration_ms: 60_000,
      tool_time_ms: null,
      tool_timing_exact: false,
      whole: true,
    })),
  };
}

/** The setup an attempt recorded: its container ran at `from`, and it was ready at `to`. */
function setup(from: number, to: number, attemptNo = 1): AgentEvent[] {
  return [
    { kind: 'lifecycle', text: 'started', at: at(from).toISOString(), attemptNo },
    { kind: 'lifecycle', text: 'workspace_ready', at: at(to).toISOString(), attemptNo },
  ];
}

function page(jobs: AgentJobApi[], events: AgentEvent[]) {
  return (
    <ConversationMetricsProvider
      job={{ state: 'done', conversationState: 'idle' }}
      jobs={jobs}
      getSteps={() => []}
    >
      <EventList events={events} jobId="job-1" />
    </ConversationMetricsProvider>
  );
}

const rows = () => screen.getAllByText('Sandbox ready').map((label) => label.parentElement!);

describe('how long a stored turn’s sandbox took', () => {
  it('shows no figure until the claim is read, then keeps it while the timing is read again', async () => {
    let answer: (value: { jobs: AgentTrajectoryJobTimingApi[] }) => void = () => undefined;
    vi.mocked(getAgentTrajectoryTimings).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    const { rerender } = render(page([stored('job-1', 1)], setup(7, 10.4)));
    // Not the workspace's 3.4s, which the whole is about to replace.
    expect(rows()[0]).toHaveTextContent(/^Sandbox ready$/);
    expect(rows()[0]).toHaveAttribute('title', 'Workspace prepared in 3.4s');

    await act(async () => answer({ jobs: [timing('job-1', [0])] }));
    expect(rows()[0]).toHaveTextContent(/^Sandbox ready10\.4s$/);
    expect(rows()[0]).toHaveAttribute(
      'title',
      'Container started in 7s, workspace prepared in 3.4s',
    );

    // Another turn makes the page read the timing again, and this read fails.
    vi.mocked(getAgentTrajectoryTimings).mockRejectedValue(new Error('offline'));
    const more = [{ ...stored('job-1', 1), revision: 9 }, stored('job-2', 2)];
    rerender(page(more, setup(7, 10.4)));
    expect(rows()[0]).toHaveTextContent(/^Sandbox ready10\.4s$/);
    await waitFor(() => expect(getAgentTrajectoryTimings).toHaveBeenCalledTimes(2));
    expect(rows()[0]).toHaveTextContent(/^Sandbox ready10\.4s$/);
  });

  it.each([
    ['the timing cannot be read', () => Promise.reject(new Error('offline'))],
    [
      'the timing says no claim',
      () => {
        const { job_id, attempts } = timing('job-1', [0]);
        return Promise.resolve({
          jobs: [{ job_id, attempts: attempts.map((one) => ({ ...one, started_at: null })) }],
        });
      },
    ],
  ])('names the workspace’s part once %s', async (_, answer) => {
    vi.mocked(getAgentTrajectoryTimings).mockImplementation(answer);
    render(page([stored('job-1', 1)], setup(7, 10.4)));
    await waitFor(() =>
      expect(rows()[0]).toHaveTextContent(/^Sandbox readyworkspace prepared in 3\.4s$/),
    );
  });

  it('times each run of a turn from its own claim', async () => {
    vi.mocked(getAgentTrajectoryTimings).mockResolvedValue({ jobs: [timing('job-1', [0, 100])] });
    render(page([stored('job-1', 1)], [...setup(5, 8), ...setup(102, 106, 2)]));
    await waitFor(() => expect(rows()[0]).toHaveTextContent(/^Sandbox ready8s$/));
    expect(rows()[1]).toHaveTextContent(/^Sandbox ready6s$/);
  });
});
