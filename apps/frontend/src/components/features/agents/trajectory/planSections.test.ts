import { describe, expect, it } from 'vitest';

import type { AttemptLog, ToldSpan } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { answer, attemptLog, call, happened, text, thinking } from '@/test/trajectories';
import {
  failedCount,
  lastMessage,
  planOf,
  sectionDuration,
  withRecordsBetween,
} from './planSections';
import { createStepsReader, type TrajectoryStep } from './trajectorySteps';
import { executionSteps, listedSteps } from './trajectoryStepText';

type Spans = NonNullable<Parameters<typeof attemptLog>[0]>;

const FAILED = { state: 'failed' } as const;

const create = (n: number, subject: string) =>
  call('TaskCreate', { subject }, `Task #${n} created successfully: ${subject}`);
const move = (n: number, status: string, fields?: Partial<ToldSpan>) =>
  call('TaskUpdate', { taskId: String(n), status }, 'Updated', fields);
const bash = (command: string, fields?: Partial<ToldSpan>) =>
  call('Bash', { command }, 'ok', fields);
/** A list written whole, by its words and their statuses. */
const write = (...todos: [string, string][]) =>
  call('TodoWrite', { todos: todos.map(([content, status]) => ({ content, status })) }, 'ok');

const allSteps = (attempts: AttemptLog[]) =>
  createStepsReader()(withRead(NO_TRAJECTORY, attempts), []);

/** The first attempt at a turn, by the turn's number. */
const run = (turn: number, ...spans: Spans) =>
  attemptLog(spans, { attempt_id: turn, job_id: `ajob_${turn}`, turn_no: turn });

const stepsOf = (...spans: Spans) => executionSteps(allSteps([run(1, ...spans)]));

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
      bash('three', FAILED),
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
    expect(todos.get('ajob_1')?.tasks.map((task) => task.status)).toEqual([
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
      move(1, 'in_progress', FAILED),
      move(1, 'in_progress', { state: 'stopped' }),
      move(1, 'in_progress', { agent: 1 }),
      call('mcp__board__TodoWrite', { todos: [{ content: 'X', status: 'in_progress' }] }, 'ok'),
      bash('one'),
    );
    expect(planOf(steps).sections).toEqual([]);
  });

  it('starts each attempt and run with nothing in progress', () => {
    const steps = executionSteps(
      allSteps([
        run(1, create(1, 'A'), move(1, 'in_progress'), bash('first')),
        attemptLog([bash('retried')], { attempt_id: 2, attempt_no: 2 }),
        attemptLog([bash('next run'), move(1, 'in_progress'), bash('resumed')], {
          attempt_id: 3,
          job_id: 'ajob_2',
          turn_no: 2,
        }),
      ]),
    );
    const { sections, sectionOf } = planOf(steps);
    expect(sectionOf.has(command(steps, 'retried').key)).toBe(false);
    expect(sectionOf.has(command(steps, 'next run').key)).toBe(false);
    expect(sections.map(({ jobId, id: todo, subject }) => [jobId, todo, subject])).toEqual([
      ['ajob_1', '1', 'A'],
      ['ajob_2', '1', 'A'],
    ]);
  });

  it('keeps two to-dos with the same words apart by their place in the list', () => {
    const steps = stepsOf(
      write(['Run tests', 'in_progress'], ['Run tests', 'pending']),
      bash('one'),
      write(['Run tests', 'completed'], ['Run tests', 'in_progress']),
      bash('two'),
    );
    const { sections, sectionOf } = planOf(steps);
    expect(sections).toHaveLength(2);
    expect(sectionOf.get(command(steps, 'two').key)).toBe(sections[1]);
  });

  it('starts with the answer that made the starting call', () => {
    const steps = stepsOf(
      ...answer(1, [create(1, 'A')]),
      ...answer(3, [text('Starting.'), move(1, 'in_progress')]),
      ...answer(6, [bash('one')]),
    );
    const { sections } = planOf(steps);
    expect(sections[0].steps.map(({ key }) => key)).toEqual(['1:3', '1:5', '1:6', '1:7']);
    expect(sections[0].key).toBe('section:1:3');
  });

  it('has nothing to group without to-dos', () => {
    const plan = planOf(stepsOf(bash('one'), bash('two')));
    expect(plan.sections).toEqual([]);
    expect(plan.todos.size).toBe(0);
  });
});

describe('a run’s to-do list', () => {
  /** A run's list as "#id words: status", then whether it is known whole. */
  const listOf = (runs: AttemptLog[], turn: number) => {
    const todos = planOf(executionSteps(allSteps(runs))).todos.get(`ajob_${turn}`);
    return todos && [...todos.tasks.map((t) => `#${t.id} ${t.subject}: ${t.status}`), todos.whole];
  };

  it('goes on from the runs before it, and a created to-do waits', () => {
    const runs = [
      run(1, create(1, 'A'), create(2, 'B'), move(2, 'in_progress')),
      run(2, bash('later'), move(1, 'completed')),
    ];
    expect(listOf(runs, 1)).toEqual(['#1 A: pending', '#2 B: in_progress', true]);
    expect(listOf(runs, 2)).toEqual(['#1 A: completed', '#2 B: in_progress', true]);
    expect(planOf(allSteps(runs)).sections.map(({ jobId }) => jobId)).toEqual(['ajob_1']);
  });

  it('is not known whole while an earlier part of it is missing', () => {
    expect(listOf([run(2, move(1, 'completed'))], 2)).toEqual(['#1 Task #1: completed', false]);
    // The numbers before it say that other to-dos were created.
    expect(listOf([run(2, create(3, 'C'))], 2)?.at(-1)).toBe(false);
    // Run 2 is not loaded: it may have created some.
    const gap = [run(1, create(1, 'A')), run(3, move(1, 'completed'))];
    expect(listOf(gap, 3)).toEqual(['#1 A: completed', false]);
    expect(listOf([run(1, create(1, 'A'), move(2, 'deleted'))], 1)?.at(-1)).toBe(false);
  });

  it('counts calls made at once in any order, and one removed since', () => {
    const only = run(1, create(2, 'B'), create(1, 'A'), move(2, 'deleted'), create(3, 'C'));
    expect(listOf([only], 1)).toEqual(['#1 A: pending', '#3 C: pending', true]);
  });

  it('starts again when a later run is given the same numbers', () => {
    const runs = [
      run(1, create(1, 'Old'), create(2, 'Older'), move(1, 'completed')),
      run(2, create(1, 'New')),
    ];
    expect(listOf(runs, 2)).toEqual(['#1 New: pending', true]);
  });

  it('is whole again once a call records all of it', () => {
    const tasks = [{ id: '4', subject: 'D', status: 'completed' }];
    const later = run(
      2,
      move(4, 'completed'),
      call('TaskList', {}, JSON.stringify({ tasks })),
      create(5, 'E'),
    );
    expect(listOf([later], 2)).toEqual(['#4 D: completed', '#5 E: pending', true]);
    // Claude Code tells of the list beside its words, too.
    const told = call('TaskList', {}, 'One task', { data: { structured_output: { tasks } } });
    expect(listOf([run(2, told)], 2)).toEqual(['#4 D: completed', true]);
  });
});

describe('a section’s time', () => {
  const during = (from: number, to?: number) => ({
    started_at: new Date(from * 1000).toISOString(),
    duration_ms: to === undefined ? null : (to - from) * 1000,
  });
  const lengthOf = (...spans: Spans) =>
    sectionDuration(planOf(stepsOf(create(1, 'A'), ...spans)).sections[0]);

  it('runs from its first recorded start to its last recorded end', () => {
    expect(lengthOf(move(1, 'in_progress', during(3, 4)), bash('one', during(5, 9)))).toBe(6000);
    // Of two that ran at once, the later end.
    const parallel = [bash('long', during(5, 12)), bash('short', during(6, 7))];
    expect(lengthOf(move(1, 'in_progress', during(3, 4)), ...parallel)).toBe(9000);
  });

  it('goes on to the end of an answer, or to the start of what has not ended', () => {
    const begun = move(1, 'in_progress', during(3, 4));
    expect(lengthOf(begun, text('Made.', during(6, 11)))).toBe(8000);
    expect(lengthOf(begun, bash('one', { state: 'open', ...during(6) }))).toBe(3000);
  });

  it('is left out when the records carry no time', () => {
    expect(lengthOf(move(1, 'in_progress'), bash('one'))).toBeNull();
  });
});

describe('lastMessage', () => {
  const last = (...spans: Spans) => lastMessage(stepsOf(...spans), 'ajob_1');

  it('is the main agent’s, and final only with no call after it', () => {
    expect(last(text('Working.'), bash('one'), text('Done.'))).toMatchObject({
      text: 'Done.',
      final: true,
    });
    const cut = { text: 'Working.', final: false };
    expect(last(text('Working.'), bash('one'))).toMatchObject(cut);
    expect(last(...answer(1, [text('Working.'), bash('one')]))).toMatchObject(cut);
    expect(last(bash('one'), text('Child', { agent: 1 }))).toBeNull();
  });

  it('is all of its texts, without what it thought', () => {
    const parts = [text('One.'), thinking('Hm.'), text('Two.')];
    expect(last(...answer(1, parts))?.text).toBe('One.\n\nTwo.');
    expect(last(thinking('Hm.'))).toBeNull();
  });

  it('is never of an attempt that another one replaced', () => {
    const attempts = [
      attemptLog([text('Half.')], { status: 'superseded' }),
      attemptLog([bash('one')], { attempt_id: 2, attempt_no: 2 }),
    ];
    expect(lastMessage(allSteps(attempts), 'ajob_1')).toBeNull();
  });
});

describe('withRecordsBetween', () => {
  const read = (...spans: Spans) => {
    const rows = listedSteps(allSteps([run(1, ...spans)]));
    const { sectionOf } = planOf(executionSteps(rows));
    return { rows, sectionOf, all: withRecordsBetween(sectionOf, rows) };
  };

  it.each(['init', 'api_retry'])('puts %s in the section around it, uncounted', (name) => {
    const { rows, sectionOf, all } = read(
      create(1, 'Fix it'),
      move(1, 'in_progress'),
      bash('one'),
      happened(name),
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
      happened('result'),
    );
    expect(all.has(rows.at(-1)!.key)).toBe(false);
  });

  it('is the plan’s own sections in a run without to-dos', () => {
    const { sectionOf, all } = read(bash('one'), happened('init'));
    expect(all).toBe(sectionOf);
  });
});
