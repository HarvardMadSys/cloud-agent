// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { storedOnClock as record } from '@/test/storedEvents';
import type { AgentJob } from '../types';
import { TrajectoryInspector } from './TrajectoryInspector';
import type { InspectorSelection } from './trajectoryInspectorTabs';
import type { RunOutcome } from './runOutcome';
import { buildTrajectorySteps, type StoredEvent } from './trajectorySteps';
import { TrajectoryView } from './TrajectoryView';

vi.mock('@/lib/api/agents', () => ({
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE: 100,
  getAgentAttemptTrajectory: vi.fn(),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('not measured')),
}));

afterEach(cleanup);

const phase = (id: number, name: string, facts: Record<string, unknown> = {}) =>
  record(id, 'lifecycle', { phase: name, ...facts });

const STAGES = [phase(3, 'started'), phase(5, 'checked_out'), phase(9, 'workspace_ready')];
const ANSWER = record(12, 'message', { text: 'Done.' });
const CLAIMED = '2026-08-19T10:00:01.000Z';

const job = (started_at: string | null, fields: Partial<AgentJobApi> = {}): AgentJobApi => ({
  ...jobRow({ id: 'job-1', repo: 'acme/widgets', ...fields }),
  turn_no: 1,
  started_at,
});

function open(
  events: StoredEvent[],
  {
    tab = 'summary',
    outcome = 'completed',
    startedAt = CLAIMED,
    detail = null,
  }: {
    tab?: 'summary' | 'raw';
    outcome?: RunOutcome | null;
    startedAt?: string | null;
    detail?: string | null;
  } = {},
) {
  const steps = buildTrajectorySteps(events, {
    isAttemptActive: () => false,
    attemptOutcome: () => outcome,
  });
  const selection: InspectorSelection = { kind: 'step', stepKey: 'setup:job-1:1', tab };
  const none = vi.fn();
  render(
    <TrajectoryInspector
      {...{ selection, steps, events }}
      jobs={[job(startedAt, { state: outcome === 'failed' ? 'failed' : 'succeeded', detail })]}
      currentJob={{ id: 'job-1', turnNo: 1 } as AgentJob}
      query=""
      onClearQuery={none}
      filter={null}
      onClearFilter={none}
      onSelectTab={none}
      onSelectStep={none}
      onClose={none}
      onOpenGitDiff={none}
    />,
  );
}

const cells = () =>
  within(screen.getByRole('table', { name: 'Setup stages' }))
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    );

it('lists each stage with its offset from the claim and its duration', () => {
  open([...STAGES, ANSWER]);

  expect(cells()).toEqual([
    ['Container started', '+2s', '2s'],
    ['Repository ready', '+4s', '2s'],
    ['Workspace ready', '+8s', '4s'],
  ]);
  fireEvent.click(screen.getByRole('button', { name: 'About Setup stages' }));
  expect(screen.getByRole('dialog', { name: 'About Setup stages' })).toHaveTextContent(
    'Times count from the host taking the run.',
  );
  expect(screen.getByRole('heading', { name: 'Sandbox setup' })).toBeInTheDocument();
  // It has no step number to say.
  expect(screen.getByText('Event · Run 1')).toBeInTheDocument();
});

it('counts from the first stage when the claim is not recorded', () => {
  open([...STAGES, ANSWER], { startedAt: null });

  expect(cells()[0]).toEqual(['Container started', '+0ms', '—']);
  fireEvent.click(screen.getByRole('button', { name: 'About Setup stages' }));
  expect(screen.getByRole('dialog', { name: 'About Setup stages' })).toHaveTextContent(
    'Times count from the first recorded stage.',
  );
});

/** The recorded reason of a failure that is not a script's own. */
const FAILURE = 'sandbox could not be prepared for this message';

it('says after which stage the setup failed, and the reason the attempt recorded', () => {
  open([...STAGES.slice(0, 2), record(7, 'error', { text: FAILURE })], { outcome: 'failed' });

  expect(cells().at(-1)).toEqual([
    `The attempt failed after this stage, before the sandbox was ready.${FAILURE}`,
  ]);
});

it('names the script that failed, with the end of its output', () => {
  const said = 'Environment setup failed (3): npm ci\nnpm ERR! 401';
  const shown = 'The environment’s setup script failed with exit code 3.\nnpm ci\nnpm ERR! 401';
  open([...STAGES.slice(0, 2), record(7, 'error', { text: said })], {
    outcome: 'failed',
    detail: said,
  });

  expect(cells().at(-1)).toEqual([
    `The attempt failed after this stage, before the sandbox was ready.${shown}`,
  ]);
});

it('gives the run’s own reason when the attempt recorded none', () => {
  open(STAGES.slice(0, 2), { outcome: 'failed', detail: 'The disk is full.' });

  expect(cells().at(-1)).toEqual([
    'The attempt failed after this stage, before the sandbox was ready.The disk is full.',
  ]);
});

it('says plainly that an attempt did not finish', () => {
  const ended = record(7, 'attempt_superseded', { reason: 'lease_expired' });
  open([...STAGES.slice(0, 2), ended], { outcome: null });

  expect(screen.getByText('Did not finish')).toBeInTheDocument();
  expect(cells().at(-1)).toEqual([
    'The attempt did not finish. No later stage was recorded.The platform ended it because its host stopped renewing the lease.',
  ]);
});

it('keeps every stored record in Raw', () => {
  open([...STAGES, ANSWER], { tab: 'raw' });

  expect(screen.getAllByRole('button', { name: /· lifecycle ·/ })).toHaveLength(3);
});

it('is a row of the list that no count of steps includes', () => {
  const events = [record(1, 'input', { text: 'Fix it' }), ...STAGES, ANSWER];
  const onSelectStep = vi.fn();
  render(
    <TrajectoryView
      events={events}
      steps={buildTrajectorySteps(events)}
      jobs={[job(CLAIMED)]}
      query=""
      onQueryChange={vi.fn()}
      filter={null}
      onFilterChange={vi.fn()}
      selectedKey={null}
      onSelectStep={onSelectStep}
      onOpenRun={vi.fn()}
    />,
  );

  const row = screen.getByRole('button', { name: /Sandbox setup/ });
  expect(row).toHaveTextContent('3 stages');
  // The figure of Chat's own setup row.
  expect(row.querySelector('[data-step-duration]')).toHaveTextContent('8s');
  expect(screen.getByText('2 steps')).toBeInTheDocument();
  fireEvent.click(row);
  expect(onSelectStep).toHaveBeenCalledWith('setup:job-1:1');
});
