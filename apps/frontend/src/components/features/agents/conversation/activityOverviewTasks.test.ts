import { describe, expect, it } from 'vitest';

import {
  applyTaskPatches,
  applyTaskSnapshot,
  type RecordedCall,
  type TaskList,
} from './activityOverviewTasks';
import type { ActivityTask, ToolActivity } from './toolActivity';
import type { AgentEvent } from '../types';

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;
type TaskActivity = Extract<ToolActivity, { kind: 'tasks' }>;

function call(
  tool: string,
  input: unknown,
  result: Partial<Pick<RecordedCall, 'index' | 'output' | 'structuredOutput'>> = {},
  overrides: Partial<ToolUseEvent> = {},
): RecordedCall {
  return {
    event: { kind: 'tool_use', tool, detail: tool, input, attemptNo: 1, ...overrides },
    index: 0,
    key: tool.toLowerCase(),
    output: undefined,
    structuredOutput: undefined,
    ...result,
  };
}

function task(fields: Partial<ActivityTask> & Pick<ActivityTask, 'subject'>): ActivityTask {
  return {
    status: undefined,
    description: undefined,
    owner: undefined,
    blockedBy: [],
    blocks: [],
    ...fields,
  };
}

function emptyList(): TaskList {
  return { tasks: new Map() };
}

/** A list holding one task with ID 1, as an earlier call left it. */
function listWithTask(activity: Partial<TaskActivity> = {}): TaskList {
  const existing = task({ id: '1', subject: 'Write the tests', status: 'pending' });
  return {
    taskActivity: { kind: 'tasks', title: 'Tasks', tasks: [existing], ...activity },
    tasks: new Map([[JSON.stringify([1, '1', null]), existing]]),
  };
}

const TODOS: TaskActivity = { kind: 'tasks', title: 'Tasks', tasks: [] };

describe('applyTaskSnapshot', () => {
  it('reads the structured result before the text result and the request', () => {
    const list = listWithTask();
    applyTaskSnapshot(
      list,
      TODOS,
      call(
        'TodoWrite',
        { todos: [{ content: 'From the request' }] },
        {
          structuredOutput: { todos: [{ id: 'a', content: 'From the structured result' }] },
          output: JSON.stringify({ todos: [{ content: 'From the text result' }] }),
        },
      ),
    );

    expect([...list.tasks.keys()]).toEqual([JSON.stringify([1, 'a', null])]);
    expect(list.taskActivity).toEqual({
      kind: 'tasks',
      title: 'Tasks',
      tasks: [task({ id: 'a', subject: 'From the structured result' })],
    });
  });

  it('falls back to the text result, then to the request', () => {
    const fromText = emptyList();
    applyTaskSnapshot(
      fromText,
      TODOS,
      call(
        'TodoWrite',
        { todos: [{ content: 'From the request' }] },
        { output: JSON.stringify([{ content: 'From the text result' }]) },
      ),
    );
    expect(fromText.taskActivity?.tasks.map(({ subject }) => subject)).toEqual([
      'From the text result',
    ]);

    const fromRequest = emptyList();
    applyTaskSnapshot(
      fromRequest,
      TODOS,
      call('TodoWrite', { todos: [{ content: 'From the request' }] }, { output: 'Todos updated' }),
    );
    expect(fromRequest.taskActivity?.tasks.map(({ subject }) => subject)).toEqual([
      'From the request',
    ]);
  });

  it('leaves the list as it was when the call records no list', () => {
    const list = listWithTask();
    const before = list.taskActivity;
    applyTaskSnapshot(list, TODOS, call('TodoWrite', { explanation: 'No rows' }));

    expect(list.taskActivity).toBe(before);
    expect(list.tasks.size).toBe(1);
  });

  it('drops deleted rows and keys a row without an ID by its position', () => {
    const list = emptyList();
    applyTaskSnapshot(
      list,
      TODOS,
      call('TodoWrite', {
        todos: [
          { content: 'Removed', status: 'deleted' },
          { content: 'Kept', status: 'pending' },
        ],
      }),
    );

    expect([...list.tasks.entries()]).toEqual([
      [JSON.stringify([1, null, 1]), task({ subject: 'Kept', status: 'pending' })],
    ]);
  });

  it('keeps the Plan title and names every other list Tasks', () => {
    const plan = emptyList();
    applyTaskSnapshot(
      plan,
      { kind: 'tasks', title: 'Plan', tasks: [], explanation: 'Why this order' },
      call('update_plan', { plan: [{ step: 'Read the code', status: 'completed' }] }),
    );
    expect(plan.taskActivity).toMatchObject({ title: 'Plan', explanation: 'Why this order' });

    const taskList = emptyList();
    applyTaskSnapshot(
      taskList,
      { kind: 'tasks', title: 'Task list', tasks: [] },
      call('TaskList', [{ id: '4', subject: 'Listed' }]),
    );
    expect(taskList.taskActivity?.title).toBe('Tasks');
  });

  it('clears the activity when no row is left', () => {
    const list = listWithTask();
    applyTaskSnapshot(
      list,
      TODOS,
      call('TodoWrite', { todos: [{ content: 'Removed', status: 'deleted' }] }),
    );

    expect(list.taskActivity).toBeUndefined();
    expect(list.tasks.size).toBe(0);
  });
});

describe('applyTaskPatches', () => {
  it('leaves the list as it was when the call records no task row', () => {
    const list = listWithTask();
    const before = list.taskActivity;
    applyTaskPatches(list, call('TaskUpdate', { note: 'no task' }));

    expect(list.taskActivity).toBe(before);
    expect(list.tasks.size).toBe(1);
  });

  it('leaves the list as it was when an update names no task ID', () => {
    const list = listWithTask();
    const before = list.taskActivity;
    applyTaskPatches(list, call('TaskUpdate', { subject: 'Which task?' }));

    expect(list.taskActivity).toBe(before);
    expect(list.tasks.size).toBe(1);
  });

  it('keys a created task without an ID by its call, or by its position without one', () => {
    const list = emptyList();
    applyTaskPatches(list, call('TaskCreate', { subject: 'First' }, {}, { sourceEventId: 12 }));
    applyTaskPatches(list, call('TaskCreate', { subject: 'Second' }, { index: 3 }));

    expect([...list.tasks.keys()]).toEqual([
      JSON.stringify([1, 'call', 12, 0]),
      JSON.stringify([1, 'call', 3, 0]),
    ]);
    expect(list.taskActivity).toEqual({
      kind: 'tasks',
      title: 'Tasks',
      tasks: [task({ subject: 'First' }), task({ subject: 'Second' })],
    });
  });

  it("reads the ID from Claude's text acknowledgement of the requested subject", () => {
    const plain = emptyList();
    applyTaskPatches(
      plain,
      call(
        'TaskCreate',
        { subject: 'Run checks' },
        { output: 'Task #3 created successfully: Run checks' },
      ),
    );
    expect([...plain.tasks.entries()]).toEqual([
      [JSON.stringify([1, '3', null]), task({ id: '3', subject: 'Run checks' })],
    ]);

    const inBlocks = emptyList();
    applyTaskPatches(
      inBlocks,
      call(
        'TaskCreate',
        { subject: 'Run checks' },
        {
          output: JSON.stringify([
            { type: 'text', text: 'Task #8 created successfully: Run checks\n' },
          ]),
        },
      ),
    );
    expect(inBlocks.taskActivity?.tasks).toEqual([task({ id: '8', subject: 'Run checks' })]);
  });

  it('ignores an acknowledgement of another subject', () => {
    const list = emptyList();
    applyTaskPatches(
      list,
      call(
        'TaskCreate',
        { subject: 'Run checks' },
        { output: 'Task #3 created successfully: Deploy' },
      ),
    );

    expect([...list.tasks.entries()]).toEqual([
      [JSON.stringify([1, 'call', 0, 0]), task({ subject: 'Run checks' })],
    ]);
  });

  it('joins a create request to the ID its structured result supplies', () => {
    const list = emptyList();
    applyTaskPatches(
      list,
      call(
        'TaskCreate',
        { subject: 'Review the change', owner: 'reviewer' },
        { structuredOutput: { task: { id: 7 } } },
      ),
    );

    expect([...list.tasks.entries()]).toEqual([
      [
        JSON.stringify([1, '7', null]),
        task({ id: '7', subject: 'Review the change', owner: 'reviewer' }),
      ],
    ]);
  });

  it("merges a call's rows for one task, so a result without a status keeps a deletion", () => {
    const list = listWithTask();
    applyTaskPatches(
      list,
      call(
        'TaskUpdate',
        { taskId: '1', status: 'deleted' },
        { output: JSON.stringify({ task: { id: '1' } }) },
      ),
    );

    expect(list.tasks.size).toBe(0);
    expect(list.taskActivity).toBeUndefined();
  });

  it("updates the task it names and keeps the earlier list's other details", () => {
    const list = listWithTask({ title: 'Plan', explanation: 'Why this order' });
    applyTaskPatches(
      list,
      call('TaskUpdate', { taskId: '1', status: 'completed', addBlocks: ['2'] }),
    );

    expect(list.taskActivity).toEqual({
      kind: 'tasks',
      title: 'Tasks',
      explanation: 'Why this order',
      tasks: [task({ id: '1', subject: 'Write the tests', status: 'completed', blocks: ['2'] })],
    });
  });
});
