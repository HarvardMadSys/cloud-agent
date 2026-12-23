import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { storedOnClock } from '@/test/storedEvents';
import {
  failedCount,
  lastMessage,
  planOf,
  sectionDuration,
  withRecordsBetween,
} from './planSections';
import { buildTrajectorySteps, type TrajectoryStep } from './trajectorySteps';
import { executionSteps, listedSteps } from './trajectoryStepText';

let id = 0;

const event = (
  type: string,
  payload: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
) => storedOnClock((id += 1), type, payload, over);

interface Options {
  over?: Partial<AgentThreadEventApi>;
  payload?: Record<string, unknown>;
  failed?: boolean;
}

function call(
  name: string,
  input: unknown,
  content = 'ok',
  { over, payload, failed }: Options = {},
): AgentThreadEventApi[] {
  const callId = `t${id + 1}`;
  return [
    event('tool_use', { id: callId, name, input, ...payload }, over),
    event('tool_result', { tool_use_id: callId, content, is_error: failed ?? false }, over),
  ];
}

const create = (n: number, subject: string) =>
  call('TaskCreate', { subject }, `Task #${n} created successfully: ${subject}`);
const move = (n: number, status: string, more?: Options) =>
  call('TaskUpdate', { taskId: String(n), status }, 'Updated', more);
const bash = (command: string, more?: Options) => call('Bash', { command }, 'ok', more);

function stepsOf(...events: AgentThreadEventApi[][]): TrajectoryStep[] {
  return executionSteps(buildTrajectorySteps(events.flat()));
}

const command = (steps: TrajectoryStep[], text: string) =>
  steps.find((step) => step.detail.includes(text))!;

describe('planOf', () => {
  it('puts each step under the one to-do in progress when it ran', () => {
    const steps = stepsOf(
      create(1, 'Generate logs'),
      create(2, 'Write analyze.py'),
      bash('before'),
      move(1, 'in_progress'),
      bash('one'),
      move(1, 'completed'),
      bash('between'),
      move(2, 'in_progress'),
      bash('two'),
      bash('three', { failed: true }),
      move(2, 'completed'),
      bash('after'),
    );
    const { sections, sectionOf, todos } = planOf(steps);
    expect(sections.map(({ id: todo, subject }) => [todo, subject])).toEqual([
      ['1', 'Generate logs'],
      ['2', 'Write analyze.py'],
    ]);
    expect(sections.map((section) => section.steps.length)).toEqual([3, 4]);
    expect(sections.map(failedCount)).toEqual([0, 1]);
    for (const loose of ['before', 'between', 'after'])
      expect(sectionOf.has(command(steps, loose).key)).toBe(false);
    expect(sectionOf.get(command(steps, 'two').key)).toBe(sections[1]);
    expect(todos.get('job-1')?.tasks.map((task) => task.status)).toEqual([
      'completed',
      'completed',
    ]);
  });

  it('leaves steps alone while two to-dos are in progress', () => {
    const steps = stepsOf(
      create(1, 'A'),
      create(2, 'B'),
      move(1, 'in_progress'),
      bash('only one'),
      move(2, 'in_progress'),
      bash('both'),
      move(1, 'completed'),
      bash('only two'),
    );
    const { sectionOf } = planOf(steps);
    expect(sectionOf.get(command(steps, 'only one').key)?.id).toBe('1');
    expect(sectionOf.has(command(steps, 'both').key)).toBe(false);
    expect(sectionOf.get(command(steps, 'only two').key)?.id).toBe('2');
  });

  it('reads a list written whole, by its words, and gives it no number', () => {
    const write = (...todos: [string, string][]) =>
      call('TodoWrite', { todos: todos.map(([content, status]) => ({ content, status })) });
    const steps = stepsOf(
      write(['A', 'in_progress'], ['B', 'pending']),
      bash('one'),
      write(['A', 'completed'], ['B', 'in_progress']),
      bash('two'),
    );
    const { sections, sectionOf } = planOf(steps);
    expect(sections.map(({ id: todo, subject }) => [todo, subject])).toEqual([
      [undefined, 'A'],
      [undefined, 'B'],
    ]);
    expect(sectionOf.get(command(steps, 'two').key)?.subject).toBe('B');
  });

  it('ignores a failed task call, a subagent’s and an MCP server’s', () => {
    const steps = stepsOf(
      create(1, 'A'),
      move(1, 'in_progress', { failed: true }),
      move(1, 'in_progress', { payload: { parent_tool_use_id: 'agent' } }),
      call('mcp__board__TodoWrite', { todos: [{ content: 'X', status: 'in_progress' }] }),
      bash('one'),
    );
    expect(planOf(steps).sections).toEqual([]);
  });

  it('starts each attempt and run with nothing in progress', () => {
    const retry = { over: { attempt_id: 2 } };
    const next = { over: { attempt_id: 3, job_id: 'job-2', turn_no: 2 } };
    const steps = stepsOf(
      create(1, 'A'),
      move(1, 'in_progress'),
      bash('first'),
      bash('retried', retry),
      bash('next run', next),
      move(1, 'in_progress', next),
      bash('resumed', next),
    );
    const { sections, sectionOf } = planOf(steps);
    expect(sectionOf.has(command(steps, 'retried').key)).toBe(false);
    expect(sectionOf.has(command(steps, 'next run').key)).toBe(false);
    expect(sections.map(({ jobId, id: todo, subject }) => [jobId, todo, subject])).toEqual([
      ['job-1', '1', 'A'],
      ['job-2', '1', 'A'],
    ]);
  });

  it('keeps two to-dos with the same words apart by their place in the list', () => {
    const write = (first: string, second: string) =>
      call('TodoWrite', {
        todos: [
          { content: 'Run tests', status: first },
          { content: 'Run tests', status: second },
        ],
      });
    const steps = stepsOf(
      write('in_progress', 'pending'),
      bash('one'),
      write('completed', 'in_progress'),
      bash('two'),
    );
    const { sections, sectionOf } = planOf(steps);
    expect(sections).toHaveLength(2);
    expect(sectionOf.get(command(steps, 'two').key)).toBe(sections[1]);
  });

  it('starts with the message that only made the starting call', () => {
    const steps = stepsOf(
      create(1, 'A'),
      [event('message', { text: 'Starting.', usage_id: 'm1' })],
      move(1, 'in_progress', { payload: { usage_id: 'm1' } }),
      bash('one'),
    );
    const { sections } = planOf(steps);
    expect(sections[0].steps.map((step) => step.kind)).toEqual(['assistant', 'tool', 'tool']);
    expect(sections[0].key).toBe(`section:${sections[0].steps[0].key}`);
  });

  it('has nothing to group without to-dos', () => {
    const plan = planOf(stepsOf(bash('one'), bash('two')));
    expect(plan.sections).toEqual([]);
    expect(plan.todos.size).toBe(0);
  });
});

describe('a run’s to-do list', () => {
  const run = (n: number): Options => ({
    over: { attempt_id: n, job_id: `job-${n}`, turn_no: n },
  });
  const createIn = (n: number, subject: string, more: Options) =>
    call('TaskCreate', { subject }, `Task #${n} created successfully: ${subject}`, more);
  /** A run's list as "#id words: status", then whether it is known whole. */
  const listOf = (steps: TrajectoryStep[], job: string) => {
    const todos = planOf(steps).todos.get(job);
    return todos && [...todos.tasks.map((t) => `#${t.id} ${t.subject}: ${t.status}`), todos.whole];
  };

  it('goes on from the runs before it, and a created to-do waits', () => {
    const steps = stepsOf(
      create(1, 'A'),
      create(2, 'B'),
      move(2, 'in_progress'),
      bash('later', run(2)),
      move(1, 'completed', run(2)),
    );
    expect(listOf(steps, 'job-1')).toEqual(['#1 A: pending', '#2 B: in_progress', true]);
    expect(listOf(steps, 'job-2')).toEqual(['#1 A: completed', '#2 B: in_progress', true]);
    expect(planOf(steps).sections.map(({ jobId }) => jobId)).toEqual(['job-1']);
  });

  it('is not known whole while an earlier part of it is missing', () => {
    expect(listOf(stepsOf(move(1, 'completed', run(2))), 'job-2')).toEqual([
      '#1 Task #1: completed',
      false,
    ]);
    // The numbers before it say that other to-dos were created.
    expect(listOf(stepsOf(createIn(3, 'C', run(2))), 'job-2')?.at(-1)).toBe(false);
    // Run 2 is not loaded: it may have created some.
    const gap = stepsOf(create(1, 'A'), move(1, 'completed', run(3)));
    expect(listOf(gap, 'job-3')).toEqual(['#1 A: completed', false]);
    const removed = stepsOf(create(1, 'A'), move(2, 'deleted'));
    expect(listOf(removed, 'job-1')?.at(-1)).toBe(false);
  });

  it('counts calls made at once in any order, and one removed since', () => {
    const steps = stepsOf(create(2, 'B'), create(1, 'A'), move(2, 'deleted'), create(3, 'C'));
    expect(listOf(steps, 'job-1')).toEqual(['#1 A: pending', '#3 C: pending', true]);
  });

  it('starts again when a later run is given the same numbers', () => {
    const steps = stepsOf(
      create(1, 'Old'),
      create(2, 'Older'),
      move(1, 'completed'),
      createIn(1, 'New', run(2)),
    );
    expect(listOf(steps, 'job-2')).toEqual(['#1 New: pending', true]);
  });

  it('is whole again once a call records all of it', () => {
    const steps = stepsOf(
      move(4, 'completed', run(2)),
      call(
        'TaskList',
        {},
        JSON.stringify({ tasks: [{ id: '4', subject: 'D', status: 'completed' }] }),
        run(2),
      ),
      createIn(5, 'E', run(2)),
    );
    expect(listOf(steps, 'job-2')).toEqual(['#4 D: completed', '#5 E: pending', true]);
  });
});

describe('a section’s time', () => {
  it('runs from its first recorded start to its last recorded end', () => {
    id = 0;
    const steps = stepsOf(create(1, 'A'), move(1, 'in_progress'), bash('one'));
    // Records 3 to 6, one second apart.
    expect(sectionDuration(planOf(steps).sections[0])).toBe(3000);
  });

  it('is left out when the records carry no time', () => {
    const untimed = { over: { created_at: null } };
    const steps = stepsOf(create(1, 'A'), move(1, 'in_progress', untimed), bash('one', untimed));
    expect(sectionDuration(planOf(steps).sections[0])).toBeNull();
  });
});

describe('lastMessage', () => {
  const say = (text: string, more: Record<string, unknown> = {}) => [
    event('message', { text, usage_id: `m${id}`, ...more }),
  ];

  it('is the main agent’s, and final only with no call after it', () => {
    const steps = stepsOf(say('Working.'), bash('one'), say('Done.'));
    expect(lastMessage(steps, 'job-1')).toMatchObject({ text: 'Done.', final: true });
    const cut = stepsOf(say('Working.'), bash('one'));
    expect(lastMessage(cut, 'job-1')).toMatchObject({ text: 'Working.', final: false });
    const child = stepsOf(say('Working.'), say('Child', { parent_tool_use_id: 'agent' }));
    expect(lastMessage(child, 'job-1')?.text).toBe('Working.');
    expect(lastMessage(stepsOf(bash('one')), 'job-1')).toBeNull();
  });
});

describe('withRecordsBetween', () => {
  const said = (phase: string) => [event('lifecycle', { phase })];
  const read = (...events: AgentThreadEventApi[][]) => {
    const rows = listedSteps(buildTrajectorySteps(events.flat()));
    const { sectionOf } = planOf(executionSteps(rows));
    return { rows, sectionOf, all: withRecordsBetween(sectionOf, rows) };
  };

  it('puts a record in the section of the steps around it, without counting it', () => {
    const { rows, sectionOf, all } = read(
      create(1, 'Fix it'),
      move(1, 'in_progress'),
      bash('one'),
      said('init'),
      bash('two'),
    );
    const record = rows.find((row) => row.diagnostic)!;
    const section = sectionOf.get(command(rows, 'one').key)!;
    expect(all.get(record.key)).toBe(section);
    expect(section.steps).not.toContain(record);
  });

  it('leaves a record after the last step out of its section', () => {
    const { rows, all } = read(
      create(1, 'Fix it'),
      move(1, 'in_progress'),
      bash('one'),
      said('result'),
    );
    expect(all.has(rows.at(-1)!.key)).toBe(false);
  });

  it('is the plan’s own sections in a run without to-dos', () => {
    const { sectionOf, all } = read(bash('one'), said('init'));
    expect(all).toBe(sectionOf);
  });
});
