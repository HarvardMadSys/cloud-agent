import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { failedCount, lastMessage, planOf, sectionDuration } from './planSections';
import { buildTrajectorySteps, type TrajectoryStep } from './trajectorySteps';
import { executionSteps } from './trajectoryStepText';

// Which to-do a step ran for, read from the recorded task calls alone.

let id = 0;
const second = (n: number) => new Date(Date.UTC(2026, 7, 19, 10, 0, n)).toISOString();

function event(
  event_type: string,
  payload: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  id += 1;
  return {
    id,
    seq: id,
    attempt_id: 1,
    job_id: 'job-1',
    turn_no: 1,
    event_type,
    payload,
    created_at: second(id),
    ...over,
  } as AgentThreadEventApi;
}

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
    // The call that starts a to-do and the one that ends it are its steps.
    expect(sections.map((section) => section.steps.length)).toEqual([3, 4]);
    expect(sections.map(failedCount)).toEqual([0, 1]);
    for (const loose of ['before', 'between', 'after'])
      expect(sectionOf.has(command(steps, loose).key)).toBe(false);
    expect(sectionOf.get(command(steps, 'two').key)).toBe(sections[1]);
    expect(todos.get('job-1')?.map((task) => task.status)).toEqual(['completed', 'completed']);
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
      call('mcp__board__TodoList', { todos: [{ content: 'X', status: 'in_progress' }] }),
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
      // The number is recorded and the words are not: they are left out.
      move(1, 'in_progress', next),
      bash('resumed', next),
    );
    const { sections, sectionOf } = planOf(steps);
    expect(sectionOf.has(command(steps, 'retried').key)).toBe(false);
    expect(sectionOf.has(command(steps, 'next run').key)).toBe(false);
    expect(sections.map(({ jobId, id: todo, subject }) => [jobId, todo, subject])).toEqual([
      ['job-1', '1', 'A'],
      ['job-2', '1', undefined],
    ]);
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
