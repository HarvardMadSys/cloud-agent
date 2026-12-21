// A task-list call read as words for its trajectory row: the to-do it added,
// the to-do it moved, or the list it wrote. The row otherwise shows the call's
// arguments as JSON, which a reader has to parse to see what changed. The raw
// arguments stay in the inspector's Payload tab.

import type { Translator } from '@/lib/i18n/translate';

import { recordedTasks } from '../conversation/toolActivity';
import { asParsedRecord, firstText, parseJsonText } from './payload';
import type { TrajectoryStep } from './trajectorySteps';

/** Claude Code's acknowledgement of a created task, which names its number. */
const CREATED = /^Task #([1-9]\d*) created successfully/;

/** The statuses a task tool records, in the words the row uses. */
const STATUS_KEY = {
  pending: 'trajectory.task.status.pending',
  in_progress: 'trajectory.task.status.inProgress',
  completed: 'trajectory.task.status.completed',
  deleted: 'trajectory.task.status.deleted',
} as const;

function toolKey(tool: string): string {
  return tool.split(/\.|__/).at(-1)?.toLowerCase() ?? '';
}

function statusText(t: Translator, status: string | undefined): string | undefined {
  if (!status) return undefined;
  return Object.hasOwn(STATUS_KEY, status)
    ? t(STATUS_KEY[status as keyof typeof STATUS_KEY])
    : status;
}

/** A task's id as recorded: text, or a whole number some runtimes record. */
function identifier(...values: unknown[]): string | undefined {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) return value.trim();
    if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  }
  return undefined;
}

function createdText(
  t: Translator,
  step: TrajectoryStep,
  input: Record<string, unknown>,
): string | null {
  // A failed call added nothing, and one without a subject has nothing to say:
  // both keep the recorded row.
  if (step.status === 'failed' || step.result?.isError) return null;
  const subject = firstText(input.subject, input.title, input.content);
  if (!subject) return null;
  const id = CREATED.exec((step.result?.text ?? '').trim())?.[1];
  return id
    ? t('trajectory.task.createdNumbered', { id, subject })
    : t('trajectory.task.created', { subject });
}

function updatedText(
  t: Translator,
  step: TrajectoryStep,
  input: Record<string, unknown>,
): string | null {
  if (step.status === 'failed' || step.result?.isError) return null;
  const id = identifier(input.taskId, input.task_id, input.id);
  if (!id) return null;
  const status = statusText(t, firstText(input.status));
  const subject = firstText(input.subject);
  const head = status
    ? t('trajectory.task.movedTo', { id, status })
    : t('trajectory.task.updated', { id });
  return subject ? `${head} · ${subject}` : head;
}

function listText(t: Translator, input: unknown): string | null {
  const tasks = recordedTasks(parseJsonText(input));
  if (!tasks.length) return null;
  const done = tasks.filter((task) => task.status === 'completed').length;
  const key = tasks.length === 1 ? 'trajectory.task.list.one' : 'trajectory.task.list.other';
  return t(key, { count: tasks.length, done });
}

/**
 * A task-list call's row text in the reader's language, or null for any
 * other step and for a call whose arguments say too little to put in words.
 */
export function taskStepText(t: Translator, step: TrajectoryStep): string | null {
  if (step.kind !== 'tool' || !step.toolName || step.payloadValue === undefined) return null;
  const key = toolKey(step.toolName);
  const input = asParsedRecord(step.payloadValue);
  if (key === 'taskcreate') return createdText(t, step, input);
  if (key === 'taskupdate') return updatedText(t, step, input);
  if (key === 'todowrite' || key === 'update_plan') {
    return step.status === 'failed' || step.result?.isError ? null : listText(t, step.payloadValue);
  }
  return null;
}

/** A tool error's text without the tag a runtime wraps it in, such as `<tool_use_error>`. */
export function withoutErrorTag(text: string): string {
  return text.replace(/^\s*<(tool_use_error|error)>([\s\S]*?)(<\/\1>\s*)?$/, '$2').trim();
}
