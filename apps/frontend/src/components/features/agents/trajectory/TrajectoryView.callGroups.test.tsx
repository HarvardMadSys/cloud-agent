// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useMemo } from 'react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AttemptLog } from '@/lib/trajectory/spans';
import { jobRow } from '@/test/agentJobs';
import { answer, attemptLog, call, text } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';

afterEach(cleanup);

/** An answer, as span 1, that read `files`: its calls are the spans from 2. */
const reads = (files: string[], failed?: string) =>
  answer(
    1,
    files.map((file) =>
      call('Read', { file_path: `src/${file}.py` }, `${file} done`, {
        state: file === failed ? 'failed' : 'done',
      }),
    ),
  );
const FOUR = reads(['r1', 'r2', 'r3', 'r4']);
const BUILD = answer(6, [call('Bash', { command: 'make build' }, 'built')]);
const RUN = attemptLog([...FOUR, ...BUILD, text('Read four files and built.')]);

interface Shown {
  attempt?: AttemptLog;
  running?: boolean;
  initialKey?: string;
}

const [ENDED, RUNNING] = (['succeeded', 'running'] as const).map((state) => [
  jobRow({
    id: 'ajob_1',
    turn_no: 1,
    state,
    task_prompt: 'Read the sources',
    current_attempt_id: 1,
  }),
]);
const live = (run: RunState) => ({ job: { id: 'ajob_1', state: 'queued' } as AgentJob, run });

function Run({ attempt = RUN, running = false, initialKey }: Shown) {
  return (
    <Harness
      attempts={useMemo(() => [attempt], [attempt])}
      jobs={running ? RUNNING : ENDED}
      live={live(running ? 'thinking' : 'done')}
      initialKey={initialKey}
    />
  );
}

const row = (no: number) => document.querySelector(`[data-step-key="1:${no}"]`);
const group = () => document.querySelector<HTMLElement>('[data-call-group]');
/** The spans of the four reads and of the build. */
const [READS, MADE] = [[2, 3, 4, 5], 7];

describe('repeated calls in the step list', () => {
  it('folds four reads by one message under one line, and leaves a single call a row', () => {
    render(<Run />);
    expect(group()).toHaveAttribute('aria-expanded', 'false');
    expect(group()).toHaveTextContent('Read');
    expect(group()).toHaveTextContent('4 calls');
    for (const no of READS) expect(row(no)).toBeNull();
    expect(row(MADE)).not.toBeNull();
    expect(document.querySelectorAll('[data-call-group]')).toHaveLength(1);
  });

  it('opens and folds on a click, with its rows under it', () => {
    render(<Run />);
    fireEvent.click(group()!);
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    for (const no of READS) expect(row(no)?.parentElement).toHaveAttribute('data-grouped', 'true');
    expect(row(MADE)?.parentElement).not.toHaveAttribute('data-grouped');
    fireEvent.click(group()!);
    expect(row(READS[0])).toBeNull();
  });

  it('opens for a step selected inside it, and stays open when the selection leaves', () => {
    render(<Run initialKey="1:4" />);
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(row(4)).toHaveAttribute('aria-current', 'true');
    fireEvent.click(row(MADE)!);
    expect(row(4)).not.toBeNull();
  });

  it('is reached by j, which opens it on the way', () => {
    render(<Run />);
    for (let press = 0; press < 3; press += 1) fireEvent.keyDown(document.body, { key: 'j' });
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(row(2)).toHaveAttribute('aria-current', 'true');
  });

  it('starts open when one of its calls failed, and says how many did', () => {
    render(<Run attempt={attemptLog(reads(['r1', 'r2', 'r3'], 'r2'))} />);
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(group()).toHaveTextContent('1 failed');
    expect(row(3)).not.toBeNull();
  });

  it('lists a search’s matches as rows, and folds again when it is cleared', () => {
    render(<Run />);
    fireEvent.change(screen.getByLabelText('Search steps'), { target: { value: 'r2.py' } });
    expect(group()).toBeNull();
    expect(row(3)).not.toBeNull();
    fireEvent.change(screen.getByLabelText('Search steps'), { target: { value: '' } });
    expect(group()).toHaveAttribute('aria-expanded', 'false');
    expect(row(3)).toBeNull();
  });

  it('keeps the group a live run is on open, and does not fold it when the run moves on', () => {
    const running = (spans: Parameters<typeof attemptLog>[0]) => (
      <Run attempt={attemptLog(spans, { status: 'running' })} running />
    );
    const { rerender } = render(running(FOUR));
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    rerender(running([...FOUR, ...BUILD]));
    expect(group()).toHaveAttribute('aria-expanded', 'true');
    expect(row(2)).not.toBeNull();
  });
});
