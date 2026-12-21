// The plan in a conversation's steps: which steps ran while one to-do was in
// progress, and each run's to-do list.
//
// Both come from the recorded task calls alone, applied one by one by the
// projection behind the To-dos and subagents window (`activityOverviewTasks`).
// A step belongs to a to-do only when it was the one to-do in progress. With
// none in progress, or several, the records do not say whose step it is, so it
// belongs to none.

import {
  applyTaskPatches,
  applyTaskSnapshot,
  type RecordedCall,
  type TaskList,
} from '../conversation/activityOverviewTasks';
import { parseToolActivity, type ActivityTask } from '../conversation/toolActivity';
import { asRecord } from './payload';
import type { TrajectoryStep } from './trajectorySteps';

/** Consecutive steps that ran while one to-do was in progress. */
export interface TodoSection {
  /** Stable while steps are added after it: from the key of its first step. */
  key: string;
  jobId: string;
  /** The to-do's recorded number or id, when the runtime gave it one. */
  id?: string;
  /** Its recorded words; left out when no call of the run recorded them. */
  subject?: string;
  steps: TrajectoryStep[];
}

export interface TrajectoryPlan {
  sections: TodoSection[];
  /** The section of each step that is in one, by step key. */
  sectionOf: ReadonlyMap<string, TodoSection>;
  /** The to-do list of each run that recorded one, by job id, as its calls left it. */
  todos: ReadonlyMap<string, ActivityTask[]>;
}

/** The task calls that name one to-do each; every other task call records the whole list. */
const ONE_TODO = new Set(['taskcreate', 'taskupdate', 'taskget']);

const REFUSED = new Set<TrajectoryStep['status']>(['failed', 'cancelled', 'unknown']);

function isSubagentStep(step: TrajectoryStep): boolean {
  const { parent_tool_use_id, agent_thread_id } = asRecord(step.sourceEvents[0]?.payload);
  return Boolean(parent_tool_use_id || agent_thread_id);
}

/**
 * Apply `step` to its attempt's to-do list when it is an accepted task call of
 * the main agent. Returns whether it was one.
 */
function applyStep(list: TaskList, step: TrajectoryStep, index: number): boolean {
  if (step.kind !== 'tool' || !step.toolName || step.payloadValue === undefined) return false;
  if (REFUSED.has(step.status) || step.result?.isError || isSubagentStep(step)) return false;
  const activity = parseToolActivity(step.toolName, step.payloadValue, step.mcpServer);
  if (activity?.kind !== 'tasks') return false;
  const answered = step.sourceEvents.find((event) => event.id === step.result?.eventIds[0]);
  const call: RecordedCall = {
    event: {
      kind: 'tool_use',
      tool: step.toolName,
      detail: '',
      input: step.payloadValue,
      attemptNo: step.attemptId,
      sourceEventId: step.anchorEventId,
    },
    index,
    key: step.toolName.split(/\.|__/).at(-1)?.toLowerCase() ?? '',
    output: step.result?.text,
    structuredOutput: asRecord(answered?.payload).structured_output,
  };
  if (ONE_TODO.has(call.key)) applyTaskPatches(list, call);
  else applyTaskSnapshot(list, activity, call);
  return true;
}

/** The one to-do in progress; null when there is none, or more than one. */
function onlyInProgress(list: TaskList): { task: ActivityTask | null; none: boolean } {
  const active = [...list.tasks.values()].filter((task) => task.status === 'in_progress');
  return { task: active.length === 1 ? active[0] : null, none: active.length === 0 };
}

/** What tells one to-do of an attempt from another: its id, or its words without one. */
function identityOf({ id, subject }: Pick<ActivityTask, 'id' | 'subject'>): string {
  return JSON.stringify(id === undefined ? [subject] : [id, null]);
}

/** The to-do's recorded words: `recordedTasks` makes some up for one known only by its id. */
function subjectOf({ id, subject }: ActivityTask): string | undefined {
  return id !== undefined && subject === `Task #${id}` ? undefined : subject;
}

/** Every section's key begins so, and no step's key does. */
const SECTION = 'section:';

/** The section steps are being added to, and the attempt and to-do it is for. */
interface OpenSection {
  section: TodoSection;
  scope: string;
  todo: string;
}

/**
 * A section that begins at `step`. Right after the message whose call `step`
 * is, when that call started the to-do, it begins with the message.
 */
function startSection(
  step: TrajectoryStep,
  previous: TrajectoryStep | undefined,
  sectionOf: Map<string, TodoSection>,
): TodoSection {
  const caller = previous?.toolKeys?.includes(step.key) ? previous : undefined;
  const key = `${SECTION}${(caller ?? step).key}`;
  const section: TodoSection = { key, jobId: step.jobId, steps: caller ? [caller] : [] };
  if (caller) sectionOf.set(caller.key, section);
  return section;
}

export function planOf(steps: readonly TrajectoryStep[]): TrajectoryPlan {
  const sections: TodoSection[] = [];
  const sectionOf = new Map<string, TodoSection>();
  const todos = new Map<string, ActivityTask[]>();
  // An attempt starts with no to-do in progress: a later attempt or run says
  // again what it is on, or its steps belong to none.
  const lists = new Map<string, TaskList>();
  let open: OpenSection | null = null;

  for (const [index, step] of steps.entries()) {
    const scope = JSON.stringify([step.jobId, step.attemptId]);
    let list = lists.get(scope);
    if (!list) lists.set(scope, (list = { tasks: new Map() }));
    const before = onlyInProgress(list);
    if (applyStep(list, step, index)) todos.set(step.jobId, [...list.tasks.values()]);
    // The call that puts the to-do in progress is the first of its steps.
    const after = onlyInProgress(list);
    const started = before.none ? after.task : null;
    const task = step.runOutcome ? null : (before.task ?? started);
    if (!task) {
      open = null;
      continue;
    }
    const todo = identityOf(task);
    if (open === null || open.scope !== scope || open.todo !== todo) {
      const section = startSection(step, started ? steps[index - 1] : undefined, sectionOf);
      sections.push(section);
      open = { section, scope, todo };
    }
    const { section } = open;
    section.steps.push(step);
    section.id = task.id;
    section.subject = subjectOf(task) ?? section.subject;
    sectionOf.set(step.key, section);
  }
  return { sections, sectionOf, todos };
}

/** The key of the step a place in the list stands for: a section's is its first step's. */
export function stepKeyOf(key: string): string {
  return key.startsWith(SECTION) ? key.slice(SECTION.length) : key;
}

export function failedCount({ steps }: TodoSection): number {
  return steps.filter((step) => step.status === 'failed').length;
}

/**
 * How long the section took: from its first step's recorded start to its last
 * recorded end. Null when the records do not carry both.
 */
export function sectionDuration({ steps }: TodoSection): number | null {
  const start = Date.parse(steps[0].timing.startedAt ?? steps[0].at ?? '');
  const ends = steps
    .map((step) => Date.parse(step.timing.finishedAt ?? step.at ?? ''))
    .filter(Number.isFinite);
  const end = Math.max(...ends);
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : null;
}

/**
 * The run's last words from the main agent: its latest message with text, and
 * whether it is final, with no call after it. Null when it wrote none.
 */
export function lastMessage(
  steps: readonly TrajectoryStep[],
  jobId: string,
): { step: TrajectoryStep; text: string; final: boolean } | null {
  const all = steps.filter((step) => step.jobId === jobId);
  // The last attempt's: an earlier one's words are not how the run ended.
  const run = all.filter((step) => step.attemptId === all.at(-1)?.attemptId);
  const textOf = (step: TrajectoryStep) =>
    (step.blocks ?? [])
      .filter((block) => block.type === 'text')
      .map((block) => block.text)
      .join('\n\n')
      .trim();
  const at = run.findLastIndex(
    (step) => step.kind === 'assistant' && !isSubagentStep(step) && textOf(step) !== '',
  );
  if (at < 0) return null;
  const final = !run.slice(at + 1).some((step) => step.kind === 'tool');
  return { step: run[at], text: textOf(run[at]), final };
}
