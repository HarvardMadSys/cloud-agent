// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ToldSpan } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { answer, attemptLog, call, happened, text } from '@/test/trajectories';
import { stepsOf } from '@/test/trajectoryHarness';
import { toDisplayJob } from '../adapt/jobAdapter';
import { runState } from '../runState';
import { TrajectoryView } from './TrajectoryView';

afterEach(cleanup);

const secondsAgo = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString();

const JOB = jobRow({
  id: 'ajob_1',
  turn_no: 1,
  state: 'running',
  runtime: 'claude-code',
  current_attempt_id: 1,
  task_prompt: 'Build it',
});

/** The answer that called `make`, which is span 3. */
const building = (fields: Partial<ToldSpan> = {}) =>
  answer(1, [
    text('Building it.', { started_at: secondsAgo(25), duration_ms: 1000 }),
    call('Bash', { command: 'make' }, null, {
      state: 'open',
      started_at: secondsAgo(20),
      ...fields,
    }),
  ]);
const BUILT = building({ state: 'done', output: 'ok', duration_ms: 5000 });

function show(spans: Parameters<typeof attemptLog>[0], query = '') {
  const attempt = attemptLog(spans, { status: 'running' });
  const job = toDisplayJob(JOB, { trajectory: withRead(NO_TRAJECTORY, [attempt]) });
  const none = vi.fn();
  render(
    <TrajectoryView
      jobId="ajob_1"
      steps={stepsOf([attempt], [JOB])}
      query={query}
      onQueryChange={none}
      filter={null}
      onFilterChange={none}
      selectedKey={null}
      onSelectStep={none}
      onOpenRun={none}
      live={{ job, run: runState(job, { latest: true }) }}
    />,
  );
}

const status = () => screen.getByRole('status', { name: 'Agent status' });
const liveRow = () => status().closest('[data-live-row]');

describe('the step in progress', () => {
  it('counts its time on the running call’s own row, and says it once to screen readers', () => {
    show(building());

    expect(status()).toHaveTextContent('Running make');
    expect(liveRow()).toHaveAttribute('data-live-row', 'step');
    // The row shows the time; its name for screen readers leaves it out.
    const row = document.querySelector('[data-step-key="1:3"]')!;
    expect(row).toHaveTextContent(/20s|21s/);
    expect(screen.getByRole('button', { name: /make.*Waiting$/ })).toBe(row);
    expect(screen.getAllByRole('timer', { name: 'Elapsed activity time' })).toHaveLength(1);
    expect(screen.getByRole('timer', { name: 'Elapsed activity time' })).toHaveAttribute(
      'aria-live',
      'off',
    );
  });

  it('counts its time on the row of an answer being written', () => {
    show([...BUILT, text('It is bu', { state: 'open', started_at: secondsAgo(3) })]);

    expect(liveRow()).toHaveAttribute('data-live-row', 'step');
    const row = screen.getByText('It is bu').closest('button')!;
    expect(row).toHaveTextContent(/Generating[34]s$/);
  });

  it('counts its time on the row of an answer that has no words yet', () => {
    const [opened] = answer(4, []);
    show([...BUILT, { ...opened, state: 'open', started_at: secondsAgo(3) }]);

    expect(status()).toHaveTextContent('Thinking…');
    expect(liveRow()).toHaveAttribute('data-live-row', 'step');
    expect(document.querySelector('[data-step-key="1:4"]')).toHaveTextContent(/Generating\d+s$/);
  });

  it('is a row of its own, last in the list, while the agent thinks', () => {
    show(BUILT);

    expect(status()).toHaveTextContent('Thinking…');
    expect(liveRow()).toHaveAttribute('data-live-row', 'own');
    expect(liveRow()?.nextElementSibling).toBeNull();
  });

  it('names the agent while its CLI starts, before the first step', () => {
    show([happened('workspace_ready', {}, { started_at: secondsAgo(2) })]);

    expect(status()).toHaveTextContent('Starting Claude Code…');
    expect(liveRow()).toHaveAttribute('data-live-row', 'own');
  });

  it('is a row of its own when the search leaves the running call out', () => {
    show(building(), 'build it');

    expect(document.querySelector('[data-step-key="1:3"]')).toBeNull();
    expect(status()).toHaveTextContent('Running make');
    expect(liveRow()).toHaveAttribute('data-live-row', 'own');
  });
});
