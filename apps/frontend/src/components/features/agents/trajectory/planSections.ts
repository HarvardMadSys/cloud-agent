// The plan in a conversation's steps: which steps ran while one to-do was in progress, and each
// run's to-do list, both from the recorded task calls alone. With no to-do in progress, or several,
// a step belongs to none. Names and statuses carry over from run to run, since a later run resumes
// the session, but a run's steps belong to a to-do only once that run says it is on it.

import {
  applyTaskPatches,
  applyTaskSnapshot,
  type RecordedCall,
  type TaskList,
} from '../conversation/activityOverviewTasks';
import { parseToolActivity, type ActivityTask } from '../conversation/toolActivity';
import { asRecord } from '@/lib/record';
import type { TrajectoryStep } from './trajectorySteps';

/** Consecutive steps that ran while one to-do was in progress. */
export interface TodoSection {
  /** From the key of its first step, so it is stable while steps are added after it. */
  key: string;
  jobId: string;
  /** The to-do's recorded number or id, when the runtime gave it one. */
  id?: string;
  /** Its recorded words; left out when no loaded call recorded them. */
  subject?: string;
  steps: TrajectoryStep[];
}

export interface PlanTodos {
  tasks: ActivityTask[];
  /** Every to-do on the agent's list is here. False while the loaded calls leave some out. */
  whole: boolean;
}

export interface TrajectoryPlan {
  sections: TodoSection[];
  /** The section of each step that is in one, by step key. */
  sectionOf: ReadonlyMap<string, TodoSection>;
  /** The to-do list of each run whose calls recorded any of it, by job id. */
  todos: ReadonlyMap<string, PlanTodos>;
}

/** The task calls that name one to-do each; every other task call records the whole list. */
const ONE_TODO = new Set(['taskcreate', 'taskupdate', 'taskget']);

const REFUSED = new Set<TrajectoryStep['status']>(['failed', 'cancelled', 'unknown']);

function isSubagentStep(step: TrajectoryStep): boolean {
  const { parent_tool_use_id, agent_thread_id } = asRecord(step.sourceEvents[0]?.payload);
  return Boolean(parent_tool_use_id || agent_thread_id);
}

/** The agent's to-do list as the calls read so far leave it, and how much of it they recorded. */
interface KnownList {
  list: TaskList;
  /** The attempt that created or listed each to-do, by its key in the list; kept once removed. */
  createdIn: Map<string, string>;
  /** Every to-do numbered up to here was accounted for by a call that recorded the whole list. */
  listed: { upTo: number; scope: string };
  /** The highest number a call named. */
  highest: number;
  /** A run is missing between the ones read. */
  gap: boolean;
  /** The statuses an earlier attempt left in progress, by key, until a call records one. */
  carried: Map<string, string>;
}

const newList = (): KnownList => ({
  list: { tasks: new Map() },
  createdIn: new Map(),
  listed: { upTo: 0, scope: '' },
  highest: 0,
  gap: false,
  carried: new Map(),
});

const numberOf = (id: string | undefined): number =>
  id !== undefined && /^[1-9]\d*$/.test(id) ? Number(id) : 0;

/** Whether an earlier attempt already had a to-do of this id: numbers are never given twice. */
function givenBefore(known: KnownList, key: string, id: string, scope: string): boolean {
  const created = known.createdIn.get(key);
  if (created !== undefined) return created !== scope;
  return numberOf(id) > 0 && numberOf(id) <= known.listed.upTo && known.listed.scope !== scope;
}

/** The agent began a new list, as in a new session: only what `scope` created is on it. */
function startAgain(known: KnownList, scope: string): void {
  known.highest = 0;
  known.gap = false;
  known.carried.clear();
  if (known.listed.scope !== scope) known.listed = { upTo: 0, scope };
  for (const key of [...known.createdIn.keys(), ...known.list.tasks.keys()]) {
    if (known.createdIn.get(key) === scope) {
      known.highest = Math.max(known.highest, numberOf(known.list.tasks.get(key)?.id));
      continue;
    }
    known.createdIn.delete(key);
    known.list.tasks.delete(key);
  }
}

/** Add the to-dos a create call recorded. One with no status waits, as the agent creates them. */
function addCreated(known: KnownList, call: RecordedCall, scope: string): void {
  const created: TaskList = { tasks: new Map() };
  applyTaskPatches(created, call);
  for (const [key, task] of created.tasks) {
    if (task.id !== undefined && givenBefore(known, key, task.id, scope)) startAgain(known, scope);
    known.createdIn.set(key, scope);
    known.highest = Math.max(known.highest, numberOf(task.id));
    known.list.tasks.set(key, { ...task, status: task.status ?? 'pending' });
  }
}

function applyNamed(known: KnownList, call: RecordedCall, named: readonly ActivityTask[]): void {
  applyTaskPatches(known.list, call);
  for (const { id } of [...named, ...known.list.tasks.values()]) {
    known.highest = Math.max(known.highest, numberOf(id));
  }
}

function replaceList(
  known: KnownList,
  activity: Parameters<typeof applyTaskSnapshot>[1],
  call: RecordedCall,
  scope: string,
): void {
  const { list } = known;
  const before = new Map(list.tasks);
  applyTaskSnapshot(list, activity, call);
  // A call that recorded no list, as one still waiting for its answer, changes none.
  const same = [...list.tasks].every(([key, task]) => before.get(key) === task);
  if (same && before.size === list.tasks.size) return;
  const upTo = Math.max(0, ...[...list.tasks.values()].map(({ id }) => numberOf(id)));
  known.createdIn = new Map([...list.tasks.keys()].map((key) => [key, scope]));
  known.listed = { upTo, scope };
  known.highest = upTo;
  known.gap = false;
  known.carried.clear();
}

/** Whether the calls read account for every to-do on the agent's list. */
function isWhole({ list, createdIn, listed, highest, gap }: KnownList): boolean {
  if (gap || [...list.tasks.keys()].some((key) => !createdIn.has(key))) return false;
  // The agent numbers its to-dos in turn, so each number past the listed ones has a create.
  const created = [...createdIn.keys()].filter((key) => numberOfKey(key) > listed.upTo);
  return created.length === highest - listed.upTo;
}

/** The number in a task's key (`taskKey` in activityOverviewTasks), or 0 without one. */
function numberOfKey(key: string): number {
  const [, id] = JSON.parse(key) as unknown[];
  return typeof id === 'string' ? numberOf(id) : 0;
}

/**
 * Apply `step` to the agent's to-do list when it is an accepted task call of the main agent.
 * Returns whether it was one.
 */
function applyStep(known: KnownList, step: TrajectoryStep, index: number, scope: string): boolean {
  if (step.kind !== 'tool' || !step.toolName || step.payloadValue === undefined) return false;
  if (REFUSED.has(step.status) || step.result?.isError || isSubagentStep(step)) return false;
  const activity = parseToolActivity(step.toolName, step.payloadValue, step.mcpServer);
  if (activity?.kind !== 'tasks') return false;
  const answered = step.sourceEvents.find((event) => event.id === step.result?.eventIds[0]);
  const call: RecordedCall = {
    // No attempt number: a to-do keeps its key from one attempt to the next.
    event: {
      kind: 'tool_use',
      tool: step.toolName,
      detail: '',
      input: step.payloadValue,
      sourceEventId: step.anchorEventId,
    },
    index,
    key: step.toolName.split(/\.|__/).at(-1)?.toLowerCase() ?? '',
    output: step.result?.text,
    structuredOutput: asRecord(answered?.payload).structured_output,
  };
  if (call.key === 'taskcreate') addCreated(known, call, scope);
  else if (ONE_TODO.has(call.key)) applyNamed(known, call, activity.tasks);
  else replaceList(known, activity, call, scope);
  for (const [key, task] of known.list.tasks) if (task.status) known.carried.delete(key);
  return true;
}

/** When `step` begins an attempt, no to-do is in progress until a call of that attempt says so. */
function beginAttempt(known: KnownList, last: TrajectoryStep, step: TrajectoryStep): void {
  if (last.jobId === step.jobId && last.attemptId === step.attemptId) return;
  // A run between them is not loaded, and may have changed the list.
  if (step.turnNo > last.turnNo + 1) known.gap = true;
  const { list, carried } = known;
  for (const [key, task] of list.tasks) {
    if (task.status !== 'in_progress') continue;
    carried.set(key, task.status);
    list.tasks.set(key, { ...task, status: undefined });
  }
}

function todosOf(known: KnownList): PlanTodos {
  const tasks = [...known.list.tasks].map(([key, task]) => ({
    ...task,
    status: task.status ?? known.carried.get(key),
  }));
  return { tasks, whole: isWhole(known) };
}

/**
 * What tells one to-do from another: its id, or its words and its place among the to-dos with
 * those words.
 */
function identityOf(task: ActivityTask, list: TaskList): string {
  const { id, subject } = task;
  if (id !== undefined) return JSON.stringify([id]);
  const alike = [...list.tasks.values()].filter(
    (other) => other.id === undefined && other.subject === subject,
  );
  return JSON.stringify([subject, alike.indexOf(task)]);
}

/** The one to-do in progress and its identity; null with several. */
function onlyInProgress(list: TaskList): { task: ActivityTask; todo: string } | 'none' | null {
  const active = [...list.tasks.values()].filter((task) => task.status === 'in_progress');
  if (active.length > 1) return null;
  return active.length === 0 ? 'none' : { task: active[0], todo: identityOf(active[0], list) };
}

/** The to-do's recorded words: `recordedTasks` makes some up for one known only by its id. */
function subjectOf({ id, subject }: ActivityTask): string | undefined {
  return id !== undefined && subject === `Task #${id}` ? undefined : subject;
}

/** Every section's key begins so, and no step's key does. */
const SECTION = 'section:';

type InProgress = ReturnType<typeof onlyInProgress>;

/**
 * The to-do `step` ran for: the one in progress before it, or the one its own call put in progress
 * when none was (`started`).
 */
function stepTodo(before: InProgress, after: InProgress, step: TrajectoryStep) {
  const started = before === 'none';
  const found = started ? after : before;
  if (step.runOutcome || found === null || found === 'none') return null;
  return { ...found, started };
}

interface OpenSection {
  section: TodoSection;
  scope: string;
  todo: string;
}

/**
 * A section that begins at `step`, or at the message whose call `step` is, when that call started
 * the to-do.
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
  const todos = new Map<string, PlanTodos>();
  const known = newList();
  const { list } = known;
  let open: OpenSection | null = null;
  let last: TrajectoryStep | undefined;

  for (const [index, step] of steps.entries()) {
    const scope = JSON.stringify([step.jobId, step.attemptId]);
    if (last) beginAttempt(known, last, step);
    last = step;
    const before = onlyInProgress(list);
    if (applyStep(known, step, index, scope)) todos.set(step.jobId, todosOf(known));
    const current = stepTodo(before, onlyInProgress(list), step);
    if (!current) {
      open = null;
      continue;
    }
    const { task, todo, started } = current;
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

/**
 * The section of each row: a record listed without a number is in the section of the steps around
 * it, so that it does not split that in two. The section does not count it.
 */
export function withRecordsBetween(
  sectionOf: ReadonlyMap<string, TodoSection>,
  rows: readonly TrajectoryStep[],
): ReadonlyMap<string, TodoSection> {
  if (sectionOf.size === 0) return sectionOf;
  const all = new Map(sectionOf);
  let before: TodoSection | undefined;
  let between: string[] = [];
  for (const row of rows) {
    if (row.diagnostic) {
      between.push(row.key);
      continue;
    }
    const section = sectionOf.get(row.key);
    if (section && section === before) for (const key of between) all.set(key, section);
    before = section;
    between = [];
  }
  return all;
}

/** The key of the step a place in the list stands for: a section's is its first step's. */
export function stepKeyOf(key: string): string {
  return key.startsWith(SECTION) ? key.slice(SECTION.length) : key;
}

export function failedCount({ steps }: Pick<TodoSection, 'steps'>): number {
  return steps.filter((step) => step.status === 'failed').length;
}

/**
 * From its first step's recorded start to its last recorded end. Null when the records do not
 * carry both.
 */
export function sectionDuration({ steps }: Pick<TodoSection, 'steps'>): number | null {
  const start = Date.parse(steps[0].timing.startedAt ?? steps[0].at ?? '');
  const ends = steps
    .map((step) => Date.parse(step.timing.finishedAt ?? step.at ?? ''))
    .filter(Number.isFinite);
  const end = Math.max(...ends);
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? end - start : null;
}

/**
 * The run's last words from the main agent, and whether they are final, with no call after them.
 * Null when it wrote none.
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
