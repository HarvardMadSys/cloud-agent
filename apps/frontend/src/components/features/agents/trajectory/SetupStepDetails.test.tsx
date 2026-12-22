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
  getAgentAttemptTelemetry: vi.fn(),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('not measured')),
}));

afterEach(cleanup);

const phase = (id: number, name: string, facts: Record<string, unknown> = {}) =>
  record(id, 'lifecycle', { phase: name, ...facts });

const STAGES = [phase(3, 'started'), phase(5, 'checked_out'), phase(9, 'workspace_ready')];
const ANSWER = record(12, 'message', { text: 'Done.' });
const CLAIMED = '2026-08-19T10:00:01.000Z';

const job = (started_at: string | null): AgentJobApi => ({
  ...jobRow({ id: 'job-1' }),
  turn_no: 1,
  started_at,
});

function open(
  events: StoredEvent[],
  {
    tab = 'summary',
    outcome = 'completed',
    startedAt = CLAIMED,
  }: { tab?: 'summary' | 'raw'; outcome?: RunOutcome; startedAt?: string | null } = {},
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
      jobs={[job(startedAt)]}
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
  expect(screen.getByText(/Times count from the host taking the run/)).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Sandbox setup' })).toBeInTheDocument();
  // It has no step number to say.
  expect(screen.getByText('Event · Run 1')).toBeInTheDocument();
});

it('counts from the first stage when the claim is not recorded', () => {
  open([...STAGES, ANSWER], { startedAt: null });

  expect(cells()[0]).toEqual(['Container started', '+0ms', '—']);
  expect(screen.getByText(/Times count from the first recorded stage/)).toBeInTheDocument();
});

it('marks the environment script that failed', () => {
  const failed = phase(7, 'environment_prepared', {
    steps: [
      { phase: 'setup', state: 'succeeded', duration_seconds: 0, ran: false, detail: 'Installed' },
      { phase: 'start', state: 'failed', duration_seconds: 1.5, detail: 'exit 1' },
    ],
  });
  open([...STAGES.slice(0, 2), failed], { outcome: 'failed' });

  expect(cells().slice(2)).toEqual([
    ['Environment scriptsFailed', '+6s', '2s'],
    ['Setup scriptCompletedInstalled', '—'],
    ['Start scriptFailedexit 1', '1.5s'],
  ]);
});

it('says after which stage a run failed that recorded no failure of its own', () => {
  open(STAGES.slice(0, 2), { outcome: 'failed' });

  expect(cells().at(-1)).toEqual([
    'The run failed after this stage, before the sandbox was ready.',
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
