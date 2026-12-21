// The primary agent's task list in the activity overview, read from the task
// calls of the selected turn and attempt.
import { recordedTasks, type ActivityTask, type ToolActivity } from './toolActivity';
import type { AgentEvent } from '../types';

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;
type TaskActivity = Extract<ToolActivity, { kind: 'tasks' }>;

/**
 * An accepted call and the result it recorded. The result is left out while
 * the call waits for it and when it was not recorded.
 */
export interface RecordedCall {
  event: ToolUseEvent;
  /** The call's position in the turn's events, which keys its rows when it has no recorded ID. */
  index: number;
  /** The tool's own name in lower case, without an MCP server's prefix. */
  key: string;
  output: string | undefined;
  structuredOutput: unknown;
}

/** The primary agent's task list as the calls read so far leave it. */
export interface TaskList {
  taskActivity?: TaskActivity;
  tasks: Map<string, ActivityTask>;
}

function parsed(value: unknown): unknown {
  if (typeof value !== 'string') return value;
  try {
    return JSON.parse(value);
  } catch {
    return undefined;
  }
}

function record(value: unknown): Record<string, unknown> | undefined {
  const result = parsed(value);
  return result && typeof result === 'object' && !Array.isArray(result)
    ? (result as Record<string, unknown>)
    : undefined;
}

function taskSnapshot(value: unknown): unknown[] | undefined {
  const result = parsed(value);
  if (Array.isArray(result)) return result;
  const input = record(result);
  const rows = input?.tasks ?? input?.plan ?? input?.todos;
  return Array.isArray(rows) ? rows : undefined;
}

function taskRows(value: unknown): Record<string, unknown>[] {
  const snapshot = taskSnapshot(value);
  if (snapshot) {
    return snapshot.flatMap((row) => {
      const task = record(row);
      return task && recordedTasks({ tasks: [task] }).length ? [task] : [];
    });
  }
  const input = record(value);
  if (!input) return [];
  const task = record(input.task) ?? input;
  return recordedTasks({ tasks: [task] }).length ? [task] : [];
}

function taskResultText(value: string): string {
  const blocks = parsed(value);
  if (Array.isArray(blocks) && blocks.length === 1) {
    const block = record(blocks[0]);
    if (block?.type === 'text' && typeof block.text === 'string') return block.text;
  }
  return value;
}

function taskKey(task: ActivityTask, event: ToolUseEvent, index: number): string {
  return JSON.stringify([event.attemptNo ?? null, task.id ?? null, task.id ? null : index]);
}

function mergeTask(previous: ActivityTask | undefined, raw: Record<string, unknown>): ActivityTask {
  const task = recordedTasks({ tasks: [raw] })[0];
  if (!previous) return task;
  const merged = { ...previous };
  if (['subject', 'step', 'content', 'title'].some((field) => typeof raw[field] === 'string')) {
    merged.subject = task.subject;
  }
  for (const field of ['status', 'description', 'owner'] as const) {
    if (typeof raw[field] === 'string' || raw[field] === null) merged[field] = task[field];
  }
  for (const [field, alias, addition] of [
    ['blockedBy', 'blocked_by', 'addBlockedBy'],
    ['blocks', 'blocks', 'addBlocks'],
  ] as const) {
    if (Array.isArray(raw[field]) || Array.isArray(raw[alias])) {
      merged[field] = task[field];
    } else if (Array.isArray(raw[addition])) {
      merged[field] = [...new Set([...previous[field], ...task[field]])];
    }
  }
  return merged;
}

/** Replace the task list with the whole list a plan or todo call recorded. */
export function applyTaskSnapshot(
  list: TaskList,
  activity: TaskActivity,
  call: RecordedCall,
): void {
  const { event, output, structuredOutput } = call;
  const { tasks } = list;
  const snapshot =
    taskSnapshot(structuredOutput) ?? taskSnapshot(output) ?? taskSnapshot(event.input);
  if (!snapshot) return;
  tasks.clear();
  for (const [rowIndex, task] of recordedTasks(snapshot).entries()) {
    if (task.status !== 'deleted') tasks.set(taskKey(task, event, rowIndex), task);
  }
  const currentTasks = [...tasks.values()];
  list.taskActivity = undefined;
  if (currentTasks.length) {
    list.taskActivity = {
      ...activity,
      title: activity.title === 'Plan' ? 'Plan' : 'Tasks',
      tasks: currentTasks,
    };
  }
}

/** The task rows a create, update or get call recorded: its request's, then its result's. */
function taskCallRows(call: RecordedCall): Record<string, unknown>[] {
  const { event, key, output, structuredOutput } = call;
  const inputRows = taskRows(event.input);
  const outputRows = taskRows(structuredOutput);
  if (!outputRows.length) outputRows.push(...taskRows(output));
  // Claude's native TaskCreate returns a text acknowledgement, not JSON.
  // Use its explicit ID only when it acknowledges this request's subject.
  if (key === 'taskcreate' && inputRows.length === 1 && !outputRows.length && output) {
    const created = /^Task #([1-9]\d*) created successfully: ([\s\S]+)$/.exec(
      taskResultText(output).trim(),
    );
    const requested = recordedTasks({ tasks: inputRows })[0];
    if (created && !requested.id && created[2].trim() === requested.subject.trim()) {
      outputRows.push({ id: created[1] });
    }
  }
  // Link the create request's details to the ID supplied by its result.
  if (
    key === 'taskcreate' &&
    inputRows.length === 1 &&
    outputRows.length === 1 &&
    !recordedTasks({ tasks: inputRows })[0].id &&
    recordedTasks({ tasks: outputRows })[0].id
  ) {
    outputRows[0] = { ...inputRows[0], ...outputRows[0] };
    inputRows.length = 0;
  }
  return [...inputRows, ...outputRows];
}

/** One call's rows as one patch per task, under the key the task list uses. */
function taskPatches(
  rows: Record<string, unknown>[],
  call: RecordedCall,
): Map<string, Record<string, unknown>> {
  const { event, index, key } = call;
  // Result acknowledgements often repeat only the ID. Merge one call's
  // patches before applying so an omitted result status cannot undo deletion.
  const patches = new Map<string, Record<string, unknown>>();
  for (const [rowIndex, raw] of rows.entries()) {
    const task = recordedTasks({ tasks: [raw] })[0];
    if (key !== 'taskcreate' && !task.id) continue;
    const callKey = JSON.stringify([
      event.attemptNo ?? null,
      'call',
      event.sourceEventId ?? index,
      rowIndex,
    ]);
    const id = task.id ? taskKey(task, event, rowIndex) : callKey;
    patches.set(id, { ...patches.get(id), ...raw });
  }
  return patches;
}

/** Apply a create, update or get call to the task list, task by task. */
export function applyTaskPatches(list: TaskList, call: RecordedCall): void {
  const { tasks } = list;
  const rows = taskCallRows(call);
  if (!rows.length) return;
  const patches = taskPatches(rows, call);
  if (!patches.size) return;
  for (const [id, raw] of patches) {
    const task = recordedTasks({ tasks: [raw] })[0];
    if (task.status === 'deleted') tasks.delete(id);
    else tasks.set(id, mergeTask(tasks.get(id), raw));
  }
  const currentTasks = [...tasks.values()];
  list.taskActivity = currentTasks.length
    ? { ...list.taskActivity, kind: 'tasks', title: 'Tasks', tasks: currentTasks }
    : undefined;
}
