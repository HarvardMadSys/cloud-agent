// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getAgentAttemptTrajectory,
  type AgentAttemptTrajectoryApi,
  type AgentJobApi,
} from '@/lib/api/agents';
import { readAnswered } from '@/lib/api/serverReach';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { APIError } from '@/lib/utils/errors';
import { jobRow } from '@/test/agentJobs';
import { deferred } from '@/test/deferred';
import { attemptLog, attemptTrajectory, call, observed, span } from '@/test/trajectories';
import { AgentReadProvider } from '../AgentReadProvider';
import { RunDetails } from './RunDetails';
import { StepTabs } from './StepDetailParts';
import { RUN_TABS, type RunTab } from './trajectoryInspectorTabs';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('@/lib/api/agents', () => ({
  getAgentAttemptTrajectory: vi.fn(),
  getAgentJobUsage: () => new Promise(() => {}),
}));

const read = vi.mocked(getAgentAttemptTrajectory);

beforeEach(() => {
  read.mockReset();
});
afterEach(cleanup);

const MEASURED = [
  observed({ process_observation_complete: false }),
  span(1, 'tool', {
    name: 'Bash',
    clock: 'exact',
    duration_ms: 3000,
    facts: { call_id: 'c1', cpu_usec: 1_500_000, mem_peak_bytes: 32 * 1024 * 1024 },
  }),
  span(2, 'process', {
    name: 'make',
    parent: 1,
    duration_ms: 2900,
    facts: { executable: '/usr/bin/make', pid: 42, exit_code: 0, cpu_usec: 1_500_000 },
  }),
];

const trajectory = (attemptId: number, spans = MEASURED) =>
  attemptTrajectory(attemptId, { duration_ms: 10_000, tool_time_ms: 3000, spans });

/** The attempts `ids` of the turn as the page has read them, each with one call unless told. */
const attemptsOf = (ids: number[], made = true): AttemptLog[] =>
  ids.map((attempt_id, index) =>
    attemptLog(
      made
        ? [call('Bash', { command: 'make' }, 'ok', { duration_ms: 3000, facts: { call_id: 'c1' } })]
        : [],
      { attempt_id, attempt_no: index + 1, job_id: 'job-1', duration_ms: 10_000 },
    ),
  );

const NO_CALLS = attemptsOf([7], false);

const row = (fields: Partial<AgentJobApi> = {}): AgentJobApi =>
  jobRow({
    id: 'job-1',
    repo: 'acme/widgets',
    turn_no: 1,
    revision: 1,
    state: 'succeeded',
    ...fields,
  });

interface Shown {
  job?: AgentJobApi;
  attempts?: AttemptLog[];
  loading?: boolean;
  failed?: boolean;
  tab?: RunTab;
  onSelectTab?: (tab: RunTab) => void;
}

const Panel = (shown: Shown) => (
  <AgentReadProvider>
    <RunDetails
      jobId="job-1"
      turnNo={1}
      tab="measurements"
      attempts={[]}
      onSelectTab={vi.fn()}
      onOpenGitDiff={vi.fn()}
      {...shown}
    />
  </AgentReadProvider>
);

/** `ids` are the turn's attempts in order. */
async function show(ids: number[], shown: Shown = {}) {
  const draw = (next: Shown) => (
    <Panel
      job={row({ current_attempt_id: ids.at(-1) ?? null })}
      attempts={attemptsOf(ids)}
      {...next}
    />
  );
  const view = render(draw(shown));
  await act(async () => {});
  return (next: Shown) => act(async () => view.rerender(draw(next)));
}

const running = (current_attempt_id = 7) => row({ state: 'running', current_attempt_id });

it('shows what was measured of each call and of each program', async () => {
  read.mockResolvedValue(trajectory(7));
  await show([7]);

  const table = await screen.findByRole('region', { name: 'Tool call measurements' });
  expect(within(table).getByText('Bash')).toBeInTheDocument();
  expect(within(table).getByText('3s')).toBeInTheDocument();
  expect(within(table).getByText('32MB')).toBeInTheDocument();
  expect(screen.getByText(/using tools/)).toBeInTheDocument();
  const programs = screen.getByRole('region', { name: 'Process details' });
  expect(within(programs).getByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.getByText('Process data is incomplete.')).toBeInTheDocument();
  expect(screen.queryByText(/^CPU and memory/)).not.toBeInTheDocument();
});

it('shows every attempt of a retried run, each with its own figures', async () => {
  read.mockImplementation(async (_job, attemptId) => trajectory(attemptId));
  await show([7, 9]);

  expect(await screen.findAllByRole('region', { name: 'Tool call measurements' })).toHaveLength(2);
  expect(screen.getAllByRole('region', { name: 'Process details' })).toHaveLength(2);
  expect(screen.getByRole('heading', { name: 'Attempt 1' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Attempt 2' })).toBeInTheDocument();
  expect(read.mock.calls.map(([, attemptId]) => attemptId)).toEqual([7, 9]);
});

it('lists the calls while the figures load, and offers to read them again when they cannot be read', async () => {
  const figures = deferred<AgentAttemptTrajectoryApi>();
  read.mockReturnValueOnce(figures.promise);
  await show([7]);
  expect(screen.getByRole('status')).toHaveTextContent('Loading this run’s details…');
  // The page knows which calls were made and how long they took.
  const table = screen.getByRole('region', { name: 'Tool call measurements' });
  expect(within(table).getByText('3s')).toBeInTheDocument();

  await act(async () => figures.reject(new APIError('No', 'INTERNAL_ERROR', 500)));
  expect(screen.getByText(/Could not load this run’s details/)).toBeInTheDocument();
  expect(table).toBeInTheDocument();

  read.mockResolvedValue(trajectory(7));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.queryByText(/Could not load/)).not.toBeInTheDocument();
});

it('lists the calls while the server does not answer', async () => {
  read.mockRejectedValueOnce(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502', 502));
  await show([7]);

  expect(screen.getByRole('status')).toHaveTextContent('Loading this run’s details…');
  expect(screen.getByRole('region', { name: 'Tool call measurements' })).toBeInTheDocument();

  read.mockResolvedValue(trajectory(7));
  act(() => readAnswered());
  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
});

it('keeps the figures it has when they cannot be read again', async () => {
  read.mockResolvedValueOnce(trajectory(7));
  const update = await show([7], { job: running() });
  read.mockRejectedValueOnce(new APIError('No', 'INTERNAL_ERROR', 500));

  await update({ job: row({ revision: 2, current_attempt_id: 7 }) });
  expect(await screen.findByText(/Could not load this run’s details/)).toBeInTheDocument();
  expect(screen.getByText('/usr/bin/make')).toBeInTheDocument();
});

it('refuses the figures of another attempt', async () => {
  read.mockResolvedValue(trajectory(8));
  await show([7]);

  expect(await screen.findByText(/Could not load this run’s details/)).toBeInTheDocument();
});

it('says what was not measured and that no call was made', async () => {
  read.mockResolvedValue(trajectory(7, []));
  await show([7], { attempts: NO_CALLS });

  expect(await screen.findByText('CPU and memory were not measured.')).toBeInTheDocument();
  expect(screen.getByText('No tool calls were recorded.')).toBeInTheDocument();
});

it('does not say that no call was made when the sandbox measured one', async () => {
  read.mockResolvedValue(trajectory(7));
  await show([7], { attempts: NO_CALLS });

  expect(await screen.findByText('/usr/bin/make')).toBeInTheDocument();
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
});

it('reads nothing for a run without an attempt', async () => {
  await show([]);

  expect(screen.getByText('This run has no recorded attempts.')).toBeInTheDocument();
  expect(read).not.toHaveBeenCalled();
});

it('lists the attempt the row names, by its id, before the page has read it', async () => {
  read.mockImplementation(async (_job, attemptId) => trajectory(attemptId));
  await show([41], { job: row({ current_attempt_id: 43 }) });

  expect(await screen.findAllByText('/usr/bin/make')).toHaveLength(2);
  expect(
    screen.getAllByRole('heading', { name: /^Attempt/ }).map((title) => title.textContent),
  ).toEqual(['Attempt 1', 'Attempt ID 43']);
});

it('moves the focus to the tab that "Open tab" opens', async () => {
  read.mockResolvedValue(trajectory(7));
  function Tabs() {
    const [tab, setTab] = useState<RunTab>('overview');
    return (
      <>
        <StepTabs idPrefix="run-job-1" tabs={RUN_TABS} active={tab} onSelect={setTab} />
        <Panel job={row()} tab={tab} onSelectTab={setTab} />
      </>
    );
  }
  render(<Tabs />);
  const section = screen
    .getByRole('heading', { name: 'Measurements' })
    .closest('section') as HTMLElement;
  fireEvent.click(within(section).getByRole('button', { name: 'Open tab' }));
  expect(screen.getByRole('tab', { name: 'Measurements' })).toHaveFocus();
});

it('says of a running attempt that its figures are still to come', async () => {
  read.mockImplementation(async (_job, attemptId) => trajectory(attemptId, []));
  await show([5, 7], { job: running() });

  expect(screen.getByText(/memory are reported when the run ends/)).toBeInTheDocument();
  // The attempt before it has ended.
  expect(screen.getAllByText('CPU and memory were not measured.')).toHaveLength(1);
});

it('says nothing is running for a turn that waits for its next attempt', async () => {
  read.mockResolvedValue(trajectory(7, []));
  await show([7], { job: row({ state: 'queued', current_attempt_id: 7 }) });

  expect(screen.getByText('CPU and memory were not measured.')).toBeInTheDocument();
});

it('keeps the opened calls when the run ends, and reads only the attempt that ran again', async () => {
  read.mockImplementation(async (_job, attemptId) =>
    trajectory(attemptId, attemptId === 7 ? [] : MEASURED),
  );
  const update = await show([5, 7], { job: running() });
  const tables = screen.getAllByRole('region', { name: 'Tool call measurements' });
  const call = tables[1].querySelector('details')!;
  call.open = true;
  read.mockClear();
  const figures = deferred<AgentAttemptTrajectoryApi>();
  read.mockReturnValue(figures.promise);

  await update({ job: row({ revision: 2, current_attempt_id: 7 }) });
  expect(read.mock.calls.map(([, attemptId]) => attemptId)).toEqual([7]);
  expect(call).toBeInTheDocument();
  // The figures of the attempt that had ended stay as they are.
  expect(screen.getAllByText('/usr/bin/make')).toHaveLength(1);

  await act(async () => figures.resolve(trajectory(7)));
  await waitFor(() => expect(screen.getAllByText('/usr/bin/make')).toHaveLength(2));
  expect(call).toBeInTheDocument();
  expect(call.open).toBe(true);
});

it('does not say that no call was made before the turn is read', async () => {
  read.mockResolvedValue(trajectory(7, []));
  const update = await show([7], { attempts: NO_CALLS, loading: true });
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
  expect(screen.getByText('Loading this run’s details…')).toBeInTheDocument();

  await update({ attempts: NO_CALLS, failed: true });
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
  expect(screen.getByText(/records could not all be read/)).toBeInTheDocument();

  await update({ attempts: NO_CALLS });
  expect(screen.getByText('No tool calls were recorded.')).toBeInTheDocument();
});

it('does not say that nothing was measured or called where the records are missing', async () => {
  const attempts = NO_CALLS.map((attempt) => ({ ...attempt, whole: false }));
  read.mockResolvedValue({ ...trajectory(7, []), whole: false });
  await show([7], { attempts });

  expect(await screen.findByText(/records could not all be read/)).toBeInTheDocument();
  expect(screen.queryByText('CPU and memory were not measured.')).not.toBeInTheDocument();
  expect(screen.queryByText('No tool calls were recorded.')).not.toBeInTheDocument();
});

it('does not say that a run has no attempts before the turn is read', async () => {
  await show([], { loading: true });

  expect(screen.queryByText('This run has no recorded attempts.')).not.toBeInTheDocument();
  expect(screen.getByText('Loading this run’s details…')).toBeInTheDocument();
});
