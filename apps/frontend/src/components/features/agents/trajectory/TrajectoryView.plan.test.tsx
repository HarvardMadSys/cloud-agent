// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useMemo, type ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, text } from '@/test/trajectories';
import { Harness, stepsOf } from '@/test/trajectoryHarness';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';

afterEach(cleanup);

const move = (n: number, status: string, second: number) =>
  call('TaskUpdate', { taskId: String(n), status }, 'ok', { started_at: at(second) });
const at = (second: number) => new Date(Date.UTC(2026, 7, 19, 10, 0, second)).toISOString();
const run = (command: string, second: number, fields = {}) =>
  call('Bash', { command }, 'ok', { started_at: at(second), duration_ms: 1000, ...fields });

/** What the run did, each span a name for its place. */
const PLAN = [
  call('TaskCreate', { subject: 'Generate logs' }, 'Task #1 created successfully: Generate logs'),
  call(
    'TaskCreate',
    { subject: 'Write analyze.py' },
    'Task #2 created successfully: Write analyze.py',
  ),
  move(1, 'in_progress', 5),
  run('make logs', 7),
  move(1, 'completed', 10),
  move(2, 'in_progress', 11),
  run('make lint', 13, { state: 'failed', output: 'broken' }),
  run('make test', 15),
];
const [CREATED, GEN, FINISHED, LINT, TEST] = [1, 4, 5, 7, 8];
const DONE = [...PLAN, move(2, 'completed', 17), text('All **done**.')];

const jobs = (['succeeded', 'failed', 'running'] as const).map((state) => [
  jobRow({
    id: 'ajob_1',
    turn_no: 1,
    state,
    task_prompt: 'Build a log analyzer',
    current_attempt_id: 1,
  }),
]);
const [SUCCEEDED, FAILED, RUNNING] = jobs;
const live = (state: RunState) => ({
  job: { id: 'ajob_1', state: 'queued' } as AgentJob,
  run: state,
});

function Run({
  spans = DONE,
  jobs = SUCCEEDED,
  ...more
}: { spans?: Parameters<typeof attemptLog>[0] } & Partial<ComponentProps<typeof Harness>>) {
  const status = jobs === RUNNING ? 'running' : 'finished';
  const attempts = useMemo(() => [attemptLog(spans, { status })], [spans, status]);
  const state = jobs === RUNNING ? 'thinking' : 'done';
  return <Harness {...{ attempts, jobs, live: live(state), ...more }} />;
}

const header = (name: RegExp) => screen.getByRole('button', { name });
const row = (no: number) => document.querySelector(`[data-step-key="1:${no}"]`);
const press = (key: string, more: object = {}) =>
  fireEvent.keyDown(document.body, { key, ...more });

describe('a finished run with to-dos', () => {
  it('starts folded, and each header says what its steps came to', () => {
    render(<Run />);
    expect(header(/^#1 Generate logs/)).toHaveAttribute('aria-expanded', 'false');
    expect(header(/^#1 Generate logs/)).toHaveTextContent(/3 steps5s$/);
    expect(header(/^#1 Generate logs/)).not.toHaveTextContent('failed');
    expect(header(/^#2 Write analyze\.py/)).toHaveTextContent('1 failed4 steps');
    expect(row(GEN)).toBeNull();
    expect(row(CREATED)).not.toBeNull();

    fireEvent.click(header(/^#1/));
    expect(row(GEN)).not.toBeNull();
    expect(row(TEST)).toBeNull();
    expect(screen.getByRole('group', { name: '#1 Generate logs' })).toContainElement(
      row(GEN) as HTMLElement,
    );
  });

  it('begins with its prompt and checklist and ends with its outcome', () => {
    const onOpenFile = vi.fn();
    const outputs = new Map([
      ['ajob_1', { jobId: 'ajob_1', files: [{ path: 'analyze.py', lines: [], add: 9, del: 1 }] }],
    ]);
    render(<Run outputs={outputs} onOpenFile={onOpenFile} />);
    const checklist = document.querySelector<HTMLElement>('[data-run-checklist]')!;
    expect(checklist).toHaveTextContent('To-dos 2 of 2 done');
    expect(within(checklist).getAllByRole('listitem')[1]).toHaveTextContent(
      '#2 Write analyze.py: Done',
    );
    const outcome = screen.getByRole('region', { name: 'Run outcome' });
    expect(outcome).toHaveTextContent('Completed');
    expect(outcome).toHaveTextContent('Final message');
    expect(outcome).toHaveTextContent('All done.');
    fireEvent.click(
      within(outcome).getByRole('button', { name: 'Open recorded diff for analyze.py' }),
    );
    expect(onOpenFile).toHaveBeenCalled();
    fireEvent.click(within(outcome).getByRole('button', { name: /Open step/ }));
    expect(document.querySelector('[aria-current="true"]')).toHaveTextContent('All **done**.');
  });

  it('names a stopped or failed run’s last words as such', () => {
    render(<Run jobs={FAILED} spans={PLAN} />);
    const outcome = screen.getByRole('region', { name: 'Run outcome' });
    expect(outcome).toHaveTextContent(/^Failed$/);
  });

  it('opens the section that holds a linked step', () => {
    render(<Run initialKey={`1:${LINT}`} />);
    expect(row(LINT)).toHaveAttribute('aria-current', 'true');
    expect(row(GEN)).toBeNull();
  });

  it('opens the section each key reaches', () => {
    render(<Run />);
    press('e');
    expect(row(LINT)).toHaveAttribute('aria-current', 'true');
    press('k');
    press('k');
    expect(row(FINISHED)).toHaveAttribute('aria-current', 'true');
  });

  it('shows matches in open sections, counted, and puts the folds back after', () => {
    render(<Run />);
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: 'make test' } });
    expect(row(TEST)).not.toBeNull();
    expect(header(/^#2/)).toHaveTextContent('1 of 4 steps');
    expect(document.querySelector('[data-run-checklist]')).toBeNull();
    expect(screen.queryByRole('region', { name: 'Run outcome' })).toBeNull();
    fireEvent.change(search, { target: { value: '' } });
    expect(row(TEST)).toBeNull();
  });

  it('keeps the selected step’s section open when the filter goes', () => {
    render(<Run />);
    press('f');
    press('e');
    fireEvent.click(row(LINT)!);
    press('f');
    press('e');
    expect(row(TEST)).not.toBeNull();
    expect(row(LINT)).toHaveAttribute('aria-current', 'true');
    expect(row(GEN)).toBeNull();
  });

  it('keeps today’s list for one subagent’s steps', () => {
    render(<Run subagentFilter="agent" />);
    expect(row(GEN)).not.toBeNull();
    expect(document.querySelector('[data-section-key]')).toBeNull();
    expect(document.querySelector('[data-run-checklist]')).toBeNull();
  });
});

describe('a run a fork inherited', () => {
  it('is faded whole, its outcome with its checklist', () => {
    const steps = stepsOf([attemptLog(DONE)], SUCCEEDED);
    render(<Run inherited={{ status: 'ready', steps }} />);
    for (const part of ['[data-run-checklist]', '[data-run-outcome]']) {
      expect(document.querySelector(part)).toHaveClass('opacity-60');
    }
  });
});

describe('a live run with to-dos', () => {
  it('has the section it is on open, without a time, and folds nothing as it moves on', () => {
    const { rerender } = render(<Run jobs={RUNNING} spans={PLAN} />);
    expect(row(TEST)).not.toBeNull();
    expect(row(GEN)).toBeNull();
    expect(header(/^#2/)).toHaveTextContent(/4 steps$|3 steps$/);
    expect(screen.queryByRole('region', { name: 'Run outcome' })).toBeNull();

    rerender(<Run />);
    expect(row(TEST)).not.toBeNull();
    expect(screen.getByRole('region', { name: 'Run outcome' })).toBeInTheDocument();
  });
});

describe('a run’s checklist', () => {
  const checklist = () => document.querySelector<HTMLElement>('[data-run-checklist]')!;

  it('says a to-do that was only created is pending', () => {
    render(<Run spans={PLAN.slice(0, 2)} />);
    expect(checklist()).toHaveTextContent('0 of 2 done');
    expect(within(checklist()).getAllByRole('listitem')[0]).toHaveTextContent(
      '#1 Generate logs: Pending',
    );
  });

  it('gives no count while part of the list is not known', () => {
    render(<Run spans={[move(3, 'completed', 1)]} />);
    expect(checklist()).toHaveTextContent('To-dos');
    expect(checklist()).not.toHaveTextContent('done');
    expect(within(checklist()).getByRole('listitem')).toHaveTextContent('To-do #3: Done');
  });
});

describe('the last message on the outcome card', () => {
  /** The message is taller than its box, with a link below the cut. */
  function tall() {
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(400);
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(160);
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: HTMLElement,
    ) {
      const top = this.tagName === 'A' ? 300 : 0;
      return { top, bottom: top + (this.tagName === 'A' ? 20 : 160), height: 20 } as DOMRect;
    });
  }
  afterEach(() => vi.restoreAllMocks());
  const LINKED = [...PLAN, text('Done. See [the notes](https://example.com/n).')];

  it('is cut with a Show more, and its links below the cut are out of the tab order', () => {
    tall();
    render(<Run spans={LINKED} />);
    const outcome = within(screen.getByRole('region', { name: 'Run outcome' }));
    const more = outcome.getByRole('button', { name: 'Show more' });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    const link = outcome.getByRole('link', { name: 'the notes' });
    expect(link).toHaveAttribute('tabindex', '-1');
    fireEvent.click(more);
    expect(link).not.toHaveAttribute('tabindex');
    expect(outcome.getByRole('button', { name: 'Show less' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('has no Show more when all of it fits', () => {
    render(<Run spans={LINKED} />);
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull();
  });
});

describe('with single keys off', () => {
  it('no key acts, and the list of keys opens from its button and says so', () => {
    render(<Run singleKeys={false} />);
    for (const key of ['j', 'e', ']', '/', 'o', '?', 'f']) press(key);
    press('O', { shiftKey: true });
    press('e');
    expect(document.querySelector('[aria-current="true"]')).toBeNull();
    expect(row(GEN)).toBeNull();
    expect(screen.getByRole('searchbox')).not.toHaveFocus();
    expect(screen.getByRole('searchbox')).not.toHaveAttribute('aria-keyshortcuts');
    expect(screen.queryByRole('dialog')).toBeNull();

    const button = screen.getByRole('button', { name: 'Keyboard shortcuts' });
    expect(button).not.toHaveAttribute('aria-keyshortcuts');
    fireEvent.click(button);
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'Single-key shortcuts are off, so only Esc works.',
    );
    expect(within(screen.getByRole('dialog')).getByRole('link')).toHaveAttribute(
      'href',
      '/settings/keyboard-shortcuts',
    );
  });
});

describe('the keys', () => {
  it('open and fold one section and all of them', () => {
    render(<Run />);
    press('O', { shiftKey: true });
    expect(row(GEN)).not.toBeNull();
    expect(row(TEST)).not.toBeNull();
    fireEvent.click(row(TEST)!);
    press('o');
    expect(row(TEST)).toBeNull();
    expect(row(GEN)).not.toBeNull();
    press('o');
    expect(row(TEST)).not.toBeNull();
    press('O', { shiftKey: true });
    expect(row(GEN)).toBeNull();
  });

  it('move focus from a row they fold to its section’s header', () => {
    render(<Run />);
    fireEvent.click(header(/^#1/));
    (row(GEN) as HTMLElement).focus();
    fireEvent.keyDown(row(GEN)!, { key: 'o' });
    expect(row(GEN)).toBeNull();
    expect(header(/^#1/)).toHaveFocus();
  });

  it('move focus to the header when O folds the section of the focused row', () => {
    render(<Run />);
    press('O', { shiftKey: true });
    (row(TEST) as HTMLElement).focus();
    fireEvent.keyDown(row(TEST)!, { key: 'O', shiftKey: true });
    expect(row(TEST)).toBeNull();
    expect(header(/^#2/)).toHaveFocus();
  });

  it('focus the search with / and set a filter with f and its letter', () => {
    render(<Run />);
    const chip = (name: RegExp) =>
      within(screen.getByRole('group', { name: 'Show only' })).getByRole('button', { name });
    for (const [key, name] of [
      ['e', /^Errors/],
      ['t', /^Tools/],
      ['m', /^Assistant/],
    ] as const) {
      press('f');
      press(key);
      expect(chip(name)).toHaveAttribute('aria-pressed', 'true');
      press('f');
      press(key);
      expect(chip(name)).toHaveAttribute('aria-pressed', 'false');
    }
    press('/');
    expect(screen.getByRole('searchbox')).toHaveFocus();
    fireEvent.keyDown(screen.getByRole('searchbox'), { key: 'O', shiftKey: true });
    expect(row(GEN)).toBeNull();
  });

  it('read a letter after f that names no filter as itself', () => {
    render(<Run />);
    press('f');
    press('j');
    expect(document.querySelector('[aria-current="true"]')).not.toBeNull();
  });
});
