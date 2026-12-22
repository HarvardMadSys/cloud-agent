// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useMemo, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { AgentJob } from '../types';
import { turnContextFromJobs } from './conversationSteps';
import { TrajectoryView } from './TrajectoryView';
import type { StepFilter } from './trajectoryNavigation';
import { buildTrajectorySteps } from './trajectorySteps';

// Calls of one tool in a row, by one message, read as one line that says how
// many there were. Whatever reaches a call inside opens the group, and a
// search or a filter lists its matches as rows.

vi.mock('@/lib/api/agents', () => ({
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE: 100,
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('not measured')),
}));

afterEach(cleanup);

let id = 0;
function event(event_type: string, payload: Record<string, unknown>): AgentThreadEventApi {
  id += 1;
  return {
    id,
    seq: id,
    attempt_id: 1,
    job_id: 'job-1',
    turn_no: 1,
    event_type,
    payload,
    created_at: new Date(Date.UTC(2026, 7, 19, 10, 0, id)).toISOString(),
  } as AgentThreadEventApi;
}
/** A call the message `usage` made, and its result. */
function call(callId: string, name: string, usage: string, input: unknown, is_error = false) {
  return [
    event('tool_use', { id: callId, name, input, usage_id: usage }),
    event('tool_result', { tool_use_id: callId, content: `${callId} done`, is_error }),
  ];
}
const reads = (usage: string, ids: string[], failed?: string) =>
  ids.flatMap((callId) =>
    call(callId, 'Read', usage, { file_path: `src/${callId}.py` }, callId === failed),
  );

const RUN = [
  ...reads('m1', ['r1', 'r2', 'r3', 'r4']),
  ...call('build', 'Bash', 'm2', { command: 'make build' }),
  event('message', { text: 'Read four files and built.', usage_id: 'm3' }),
];

function Harness({
  events = RUN,
  state = 'succeeded',
  initial,
}: {
  events?: AgentThreadEventApi[];
  state?: string;
  initial?: string;
}) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const [selected, setSelected] = useState<string | null>(initial ?? null);
  const jobs = useMemo(
    () => [
      {
        id: 'job-1',
        turn_no: 1,
        state,
        task_prompt: 'Read the sources',
        current_attempt_id: 1,
        created_at: null,
      } as AgentJobApi,
    ],
    [state],
  );
  const steps = useMemo(
    () => buildTrajectorySteps(events, turnContextFromJobs(jobs)),
    [events, jobs],
  );
  return (
    <TrajectoryView
      events={events}
      steps={steps}
      jobs={jobs}
      query={query}
      onQueryChange={setQuery}
      filter={filter}
      onFilterChange={setFilter}
      selectedKey={selected}
      onSelectStep={setSelected}
      onOpenRun={vi.fn()}
      live={{
        job: { id: 'job-1', state: 'queued', attempts: [] } as unknown as AgentJob,
        run: (state === 'running' ? 'running' : 'done') as never,
      }}
    />
  );
}

const KEY = (callId: string) => `tool:job-1:1:${callId}`;
const row = (callId: string) => document.querySelector(`[data-step-key="${KEY(callId)}"]`);
const group = () => document.querySelector<HTMLElement>('[data-call-group]');

describe('repeated calls in the step list', () => {
  it('folds four reads by one message under one line, and leaves a single call a row', () => {
    render(<Harness />);
    expect(group()).toHaveAttribute('aria-expanded', 'false');
    expect(group()).toHaveTextContent('Read');
    expect(group()).toHaveTextContent('4 calls');
    expect(row('r1')).toBeNull();
    expect(row('r4')).toBeNull();
    expect(row('build')).not.toBeNull();
    expect(document.querySelectorAll('[data-call-group]')).toHaveLength(1);
  });

  it('opens and folds on a click, with its rows under it', () => {
    render(<Harness />);
    fireEvent.click(group()!);
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    for (const callId of ['r1', 'r2', 'r3', 'r4']) {
      expect(row(callId)?.parentElement).toHaveAttribute('data-grouped', 'true');
    }
    expect(row('build')?.parentElement).not.toHaveAttribute('data-grouped');
    fireEvent.click(group()!);
    expect(row('r1')).toBeNull();
  });

  it('opens for a step selected inside it, and stays open when the selection leaves', () => {
    render(<Harness initial={KEY('r3')} />);
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(row('r3')).toHaveAttribute('aria-current', 'true');
    fireEvent.click(row('build')!);
    expect(row('r3')).not.toBeNull();
  });

  it('is reached by j, which opens it on the way', () => {
    render(<Harness />);
    // The steps in order: the prompt, the message that read, then its four reads.
    for (let press = 0; press < 3; press += 1) fireEvent.keyDown(document.body, { key: 'j' });
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(row('r1')).toHaveAttribute('aria-current', 'true');
  });

  it('starts open when one of its calls failed, and says how many did', () => {
    render(<Harness events={[...reads('m1', ['r1', 'r2', 'r3'], 'r2')]} />);
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(group()).toHaveTextContent('1 failed');
    expect(row('r2')).not.toBeNull();
  });

  it('lists a search’s matches as rows, and folds again when it is cleared', () => {
    render(<Harness />);
    fireEvent.change(screen.getByLabelText('Search steps'), { target: { value: 'r2.py' } });
    expect(group()).toBeNull();
    expect(row('r2')).not.toBeNull();
    fireEvent.change(screen.getByLabelText('Search steps'), { target: { value: '' } });
    expect(group()).toHaveAttribute('aria-expanded', 'false');
    expect(row('r2')).toBeNull();
  });

  it('keeps the group a live run is on open, and does not fold it when the run moves on', () => {
    const { rerender } = render(
      <Harness events={reads('m1', ['r1', 'r2', 'r3'])} state="running" />,
    );
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    rerender(
      <Harness
        events={[
          ...reads('m1', ['r1', 'r2', 'r3']),
          ...call('build', 'Bash', 'm2', { command: 'make build' }),
        ]}
        state="running"
      />,
    );
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(row('r1')).not.toBeNull();
  });
});
