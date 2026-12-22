// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useMemo, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { AgentJob } from '../types';
import type { RecordedTurnOutputs } from '../conversation/recordedTurnOutputs';
import type { InheritedSteps } from '../fork/forkLineage';
import { turnContextFromJobs } from './conversationSteps';
import { TrajectoryView } from './TrajectoryView';
import type { StepFilter } from './trajectoryNavigation';
import { buildTrajectorySteps } from './trajectorySteps';

// A run with to-dos reads as its plan: the checklist below its prompt, a
// section of steps per to-do, and the outcome at its end. Whatever reaches a
// step inside a folded section opens it.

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
function call(callId: string, name: string, input: unknown, content = 'ok', is_error = false) {
  return [
    event('tool_use', { id: callId, name, input }),
    event('tool_result', { tool_use_id: callId, content, is_error }),
  ];
}
const move = (n: number, status: string) =>
  call(`m${n}${status}`, 'TaskUpdate', { taskId: String(n), status });

const PLAN = [
  ...call(
    'n1',
    'TaskCreate',
    { subject: 'Generate logs' },
    'Task #1 created successfully: Generate logs',
  ),
  ...call(
    'n2',
    'TaskCreate',
    { subject: 'Write analyze.py' },
    'Task #2 created successfully: Write analyze.py',
  ),
  ...move(1, 'in_progress'),
  ...call('gen', 'Bash', { command: 'make logs' }),
  ...move(1, 'completed'),
  ...move(2, 'in_progress'),
  ...call('lint', 'Bash', { command: 'make lint' }, 'broken', true),
  ...call('test', 'Bash', { command: 'make test' }),
];
const END = [...move(2, 'completed'), event('message', { text: 'All **done**.', usage_id: 'z' })];

function jobRow(state: string): AgentJobApi {
  return {
    id: 'job-1',
    turn_no: 1,
    state,
    task_prompt: 'Build a log analyzer',
    current_attempt_id: 1,
    created_at: null,
  } as AgentJobApi;
}

interface Props {
  events?: AgentThreadEventApi[];
  state?: string;
  outputs?: Map<string, RecordedTurnOutputs>;
  onOpenFile?: () => void;
  initial?: string;
  subagentFilter?: string;
  singleKeys?: boolean;
  inherited?: InheritedSteps;
}

function Harness({ events = [...PLAN, ...END], state = 'succeeded', initial, ...more }: Props) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const [selected, setSelected] = useState<string | null>(initial ?? null);
  const jobs = useMemo(() => [jobRow(state)], [state]);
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
      {...more}
    />
  );
}

const header = (name: RegExp) => screen.getByRole('button', { name });
const row = (callId: string) => document.querySelector(`[data-step-key="tool:job-1:1:${callId}"]`);
const press = (key: string, more: object = {}) =>
  fireEvent.keyDown(document.body, { key, ...more });

describe('a finished run with to-dos', () => {
  it('starts folded, and each header says what its steps came to', () => {
    render(<Harness />);
    expect(header(/^#1 Generate logs/)).toHaveAttribute('aria-expanded', 'false');
    expect(header(/^#1 Generate logs/)).toHaveTextContent(/3 steps5s$/);
    expect(header(/^#1 Generate logs/)).not.toHaveTextContent('failed');
    expect(header(/^#2 Write analyze\.py/)).toHaveTextContent('1 failed4 steps');
    expect(row('gen')).toBeNull();
    // The steps before the first to-do stay in the list.
    expect(row('n1')).not.toBeNull();

    fireEvent.click(header(/^#1/));
    expect(row('gen')).not.toBeNull();
    expect(row('test')).toBeNull();
    expect(screen.getByRole('group', { name: '#1 Generate logs' })).toContainElement(
      row('gen') as HTMLElement,
    );
  });

  it('begins with its prompt and checklist and ends with its outcome', () => {
    const onOpenFile = vi.fn();
    const outputs = new Map([
      ['job-1', { jobId: 'job-1', files: [{ path: 'analyze.py', lines: [], add: 9, del: 1 }] }],
    ]);
    render(<Harness outputs={outputs} onOpenFile={onOpenFile} />);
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
    render(<Harness state="failed" events={PLAN} />);
    const outcome = screen.getByRole('region', { name: 'Run outcome' });
    expect(outcome).toHaveTextContent(/^Failed$/);
  });

  it('opens the section that holds a linked step', () => {
    render(<Harness initial="tool:job-1:1:lint" />);
    expect(row('lint')).toHaveAttribute('aria-current', 'true');
    expect(row('gen')).toBeNull();
  });

  it('opens the section each key reaches', () => {
    render(<Harness />);
    press('e');
    expect(row('lint')).toHaveAttribute('aria-current', 'true');
    press('k');
    press('k');
    expect(row('m1completed')).toHaveAttribute('aria-current', 'true');
  });

  it('shows matches in open sections, counted, and puts the folds back after', () => {
    render(<Harness />);
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: 'make test' } });
    expect(row('test')).not.toBeNull();
    expect(header(/^#2/)).toHaveTextContent('1 of 4 steps');
    expect(document.querySelector('[data-run-checklist]')).toBeNull();
    expect(screen.queryByRole('region', { name: 'Run outcome' })).toBeNull();
    fireEvent.change(search, { target: { value: '' } });
    expect(row('test')).toBeNull();
  });

  it('keeps the selected step’s section open when the filter goes', () => {
    render(<Harness />);
    press('f');
    press('e');
    fireEvent.click(row('lint')!);
    press('f');
    press('e');
    expect(row('test')).not.toBeNull();
    expect(row('lint')).toHaveAttribute('aria-current', 'true');
    expect(row('gen')).toBeNull();
  });

  it('keeps today’s list for one subagent’s steps', () => {
    render(<Harness subagentFilter="agent" />);
    expect(row('gen')).not.toBeNull();
    expect(document.querySelector('[data-section-key]')).toBeNull();
    expect(document.querySelector('[data-run-checklist]')).toBeNull();
  });
});

describe('a run a fork inherited', () => {
  it('is faded whole, its outcome with its checklist', () => {
    const events = [...PLAN, ...END];
    const inherited = {
      status: 'ready' as const,
      steps: buildTrajectorySteps(events, turnContextFromJobs([jobRow('succeeded')])),
    };
    render(<Harness events={events} inherited={inherited} />);
    for (const part of ['[data-run-checklist]', '[data-run-outcome]']) {
      expect(document.querySelector(part)).toHaveClass('opacity-60');
    }
  });
});

describe('a live run with to-dos', () => {
  it('has the section it is on open, without a time, and folds nothing as it moves on', () => {
    const { rerender } = render(<Harness state="running" events={PLAN} />);
    expect(row('test')).not.toBeNull();
    expect(row('gen')).toBeNull();
    expect(header(/^#2/)).toHaveTextContent(/4 steps$|3 steps$/);
    expect(screen.queryByRole('region', { name: 'Run outcome' })).toBeNull();

    rerender(<Harness state="succeeded" events={[...PLAN, ...END]} />);
    expect(row('test')).not.toBeNull();
    expect(screen.getByRole('region', { name: 'Run outcome' })).toBeInTheDocument();
  });
});

describe('a run’s checklist', () => {
  const checklist = () => document.querySelector<HTMLElement>('[data-run-checklist]')!;

  it('says a to-do that was only created is pending', () => {
    render(<Harness events={PLAN.slice(0, 4)} />);
    expect(checklist()).toHaveTextContent('0 of 2 done');
    expect(within(checklist()).getAllByRole('listitem')[0]).toHaveTextContent(
      '#1 Generate logs: Pending',
    );
  });

  it('gives no count while part of the list is not known', () => {
    render(<Harness events={move(3, 'completed')} />);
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
  const events = [
    ...PLAN,
    event('message', { text: 'Done. See [the notes](https://example.com/n).', usage_id: 'z' }),
  ];

  it('is cut with a Show more, and its links below the cut are out of the tab order', () => {
    tall();
    render(<Harness events={events} />);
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
    render(<Harness events={events} />);
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull();
  });
});

describe('with single keys off', () => {
  it('no key acts, and the list of keys opens from its button and says so', () => {
    render(<Harness singleKeys={false} />);
    for (const key of ['j', 'e', ']', '/', 'o', '?', 'f']) press(key);
    press('O', { shiftKey: true });
    press('e');
    expect(document.querySelector('[aria-current="true"]')).toBeNull();
    expect(row('gen')).toBeNull();
    expect(screen.getByRole('searchbox')).not.toHaveFocus();
    expect(screen.getByRole('searchbox')).not.toHaveAttribute('aria-keyshortcuts');
    expect(screen.queryByRole('dialog')).toBeNull();

    const button = screen.getByRole('button', { name: 'Keyboard shortcuts' });
    expect(button).not.toHaveAttribute('aria-keyshortcuts');
    fireEvent.click(button);
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'Single-key shortcuts are off. Of these keys, only Esc works.',
    );
    expect(within(screen.getByRole('dialog')).getByRole('link')).toHaveAttribute(
      'href',
      '/settings/keyboard-shortcuts',
    );
  });
});

describe('the keys', () => {
  it('open and fold one section and all of them', () => {
    render(<Harness />);
    press('O', { shiftKey: true });
    expect(row('gen')).not.toBeNull();
    expect(row('test')).not.toBeNull();
    fireEvent.click(row('test')!);
    press('o');
    expect(row('test')).toBeNull();
    expect(row('gen')).not.toBeNull();
    press('o');
    expect(row('test')).not.toBeNull();
    press('O', { shiftKey: true });
    expect(row('gen')).toBeNull();
  });

  it('move focus from a row they fold to its section’s header', () => {
    render(<Harness />);
    fireEvent.click(header(/^#1/));
    (row('gen') as HTMLElement).focus();
    fireEvent.keyDown(row('gen')!, { key: 'o' });
    expect(row('gen')).toBeNull();
    expect(header(/^#1/)).toHaveFocus();
  });

  it('move focus to the header when O folds the section of the focused row', () => {
    render(<Harness />);
    press('O', { shiftKey: true });
    (row('test') as HTMLElement).focus();
    fireEvent.keyDown(row('test')!, { key: 'O', shiftKey: true });
    expect(row('test')).toBeNull();
    expect(header(/^#2/)).toHaveFocus();
  });

  it('focus the search with / and set a filter with f and its letter', () => {
    render(<Harness />);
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
    // In the field they are letters.
    fireEvent.keyDown(screen.getByRole('searchbox'), { key: 'O', shiftKey: true });
    expect(row('gen')).toBeNull();
  });

  it('read a letter after f that names no filter as itself', () => {
    render(<Harness />);
    press('f');
    press('j');
    expect(document.querySelector('[aria-current="true"]')).not.toBeNull();
  });
});
