// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import { agentLiveStatus } from './agentLiveStatus';
import { TrajectoryView } from './TrajectoryView';
import { buildTrajectorySteps } from './trajectorySteps';

afterEach(cleanup);

function stored(id: number, event_type: string, payload: Record<string, unknown>) {
  return {
    id,
    job_id: 'job-1',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: new Date(Date.now() - 20_000).toISOString(),
  } satisfies AgentThreadEventApi;
}

const CALL = stored(2, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'make' } });
const EVENTS = [stored(1, 'message', { text: 'Building it.', usage_id: 'm1' }), CALL];

/** The list of a run with these records so far, as the page draws it. */
function show(events: AgentThreadEventApi[], query = '', phase: RunState = 'thinking') {
  const live = agentLiveStatus(
    { id: 'job-1', state: 'running', runtime: 'claude-code', current_attempt_id: 1 },
    events,
  );
  const run = live?.tool ? 'runningTool' : phase;
  const job = {
    id: 'job-1',
    state: 'running',
    runtime: 'claude-code',
    liveNote: live?.note,
    liveNoteStartedAt: live?.startedAt,
    liveTool: live?.tool,
  } as AgentJob;
  return render(
    <TrajectoryView
      events={events}
      steps={buildTrajectorySteps(events, { isAttemptActive: () => true })}
      query={query}
      onQueryChange={vi.fn()}
      filter={null}
      onFilterChange={vi.fn()}
      selectedKey={null}
      onSelectStep={vi.fn()}
      onOpenRun={vi.fn()}
      live={{ job, run }}
    />,
  );
}

const status = () => screen.getByRole('status', { name: 'Agent status' });
const liveRow = () => status().closest('[data-live-row]');

describe('the step in progress', () => {
  it('counts its time on the running call’s own row, and says it once to screen readers', () => {
    show(EVENTS);

    expect(status()).toHaveTextContent('Running make');
    expect(liveRow()).toHaveAttribute('data-live-row', 'step');
    // The row shows the time; its name for screen readers leaves it out.
    const row = document.querySelector('[data-step-key="tool:job-1:1:t1"]')!;
    expect(row).toHaveTextContent(/20s|21s/);
    expect(screen.getByRole('button', { name: /make.*Waiting$/ })).toBe(row);
    expect(screen.getAllByRole('timer', { name: 'Elapsed activity time' })).toHaveLength(1);
    expect(screen.getByRole('timer', { name: 'Elapsed activity time' })).toHaveAttribute(
      'aria-live',
      'off',
    );
  });

  it('is a row of its own, last in the list, while the agent thinks', () => {
    show([...EVENTS, stored(3, 'tool_result', { tool_use_id: 't1', content: 'ok' })]);

    expect(status()).toHaveTextContent('Thinking…');
    expect(liveRow()).toHaveAttribute('data-live-row', 'own');
    expect(liveRow()?.nextElementSibling).toBeNull();
  });

  it('names the agent while its CLI starts, before the first step', () => {
    show([stored(1, 'lifecycle', { phase: 'workspace_ready' })], '', 'starting');

    expect(status()).toHaveTextContent('Starting Claude Code…');
    expect(liveRow()).toHaveAttribute('data-live-row', 'own');
  });

  it('is a row of its own when the search leaves the running call out', () => {
    show([...EVENTS, stored(3, 'user_message', { text: 'Use release.' })], 'building');

    expect(document.querySelectorAll('[data-step-key]')).toHaveLength(2);
    expect(status()).toHaveTextContent('Running make');
  });
});
