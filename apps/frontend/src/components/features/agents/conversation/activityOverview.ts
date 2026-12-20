import {
  parseToolActivity,
  recordedAgentStates,
  recordedAgentTargets,
  recordedDelegationReply,
  recordedTasks,
  type ActivityTask,
  type DelegationReply,
  type ToolActivity,
} from './toolActivity';
import type { AgentEvent } from '../types';

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;
type TaskActivity = Extract<ToolActivity, { kind: 'tasks' }>;
type DelegationActivity = Extract<ToolActivity, { kind: 'delegation' }>;

export interface OverviewSubagent {
  key: string;
  activity: DelegationActivity;
  sourceEvent: ToolUseEvent;
  lastEvent?: ToolUseEvent;
  reply?: DelegationReply;
}

export interface ActivityOverview {
  taskActivity?: TaskActivity;
  subagents: OverviewSubagent[];
}

export function hasActivityOverview(overview: ActivityOverview): boolean {
  return Boolean(overview.taskActivity?.tasks.length || overview.subagents.length);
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

function toolKey(event: ToolUseEvent): string {
  return event.tool.split(/\.|__/).at(-1)?.toLowerCase() ?? '';
}

function isLaunch(event: ToolUseEvent): boolean {
  return ['agent', 'task', 'spawn_agent'].includes(toolKey(event));
}

/**
 * Whether a call starts a subagent: the runtime's own delegation, not an MCP
 * tool that shares its name. A run of calls keeps it in view however long the
 * run grows, since it is where a subagent's work begins.
 */
export function startsSubagent(event: ToolUseEvent): boolean {
  return (
    isLaunch(event) &&
    parseToolActivity(event.tool, event.input, event.mcpServer)?.kind === 'delegation'
  );
}

function replyOf(event: ToolUseEvent): DelegationReply | undefined {
  return recordedDelegationReply({
    tool: event.tool,
    input: event.input,
    resultState: event.resultState,
    output: event.output?.join('\n'),
    isError: event.outputIsError,
    structuredOutput: event.structuredOutput,
    outputTruncated: event.outputTruncated,
  });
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

function accepted(event: ToolUseEvent): boolean {
  return (
    !event.outputIsError && !['failed', 'cancelled', 'unknown'].includes(event.resultState ?? '')
  );
}

/**
 * An accepted call and the result it recorded. The result is left out while
 * the call waits for it and when it was not recorded.
 */
interface RecordedCall {
  event: ToolUseEvent;
  /** The call's position in the turn's events, which keys its rows when it has no recorded ID. */
  index: number;
  /** The tool's own name in lower case, without an MCP server's prefix. */
  key: string;
  output: string | undefined;
  structuredOutput: unknown;
}

/** The primary agent's task list as the calls read so far leave it. */
interface TaskList {
  taskActivity?: TaskActivity;
  tasks: Map<string, ActivityTask>;
}

function recordedCall(event: ToolUseEvent, index: number): RecordedCall {
  const output =
    event.resultState === 'waiting' || event.resultState === 'not_recorded'
      ? undefined
      : event.output?.join('\n');
  const structuredOutput =
    event.resultState === 'waiting' || event.resultState === 'not_recorded'
      ? undefined
      : event.structuredOutput;
  const key = toolKey(event);
  return { event, index, key, output, structuredOutput };
}

/** Add the row of a subagent launch that failed or was cancelled. */
function recordFailedLaunch(
  subagents: Map<string, OverviewSubagent>,
  activity: ToolActivity,
  event: ToolUseEvent,
  index: number,
): void {
  // A launch that failed or was interrupted is still delegated work. It
  // claims no agent identity or state, so it cannot change another row.
  if (activity.kind === 'delegation' && isLaunch(event) && event.resultState !== 'unknown') {
    const id = JSON.stringify([
      event.attemptNo ?? null,
      'call',
      event.activityKey ?? event.sourceEventId ?? index,
    ]);
    subagents.set(id, {
      key: id,
      activity: { ...activity, targets: [], states: [] },
      sourceEvent: event,
      reply: replyOf(event) ?? {
        state: event.resultState === 'cancelled' ? 'cancelled' : 'failed',
      },
    });
  }
}

/** Replace the task list with the whole list a plan or todo call recorded. */
function applyTaskSnapshot(list: TaskList, activity: TaskActivity, call: RecordedCall): void {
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
function applyTaskPatches(list: TaskList, call: RecordedCall): void {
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

/** An agent's activity with one call's details over what earlier calls recorded. */
function mergedDelegation(
  activity: DelegationActivity,
  previous: OverviewSubagent | undefined,
  firstLaunch: boolean | undefined,
  states: DelegationActivity['states'],
  target: string | undefined,
): DelegationActivity {
  const agentStates = new Map(previous?.activity.states.map((state) => [state.id, state]));
  for (const state of states) {
    if (state.id === target) agentStates.set(state.id, state);
  }
  const merged: DelegationActivity = {
    ...(previous?.activity ?? activity),
    ...(firstLaunch ? { title: activity.title } : {}),
    targets: target ? [target] : [],
    states: [...agentStates.values()],
  };
  for (const field of ['description', 'agentType', 'model', 'prompt', 'background'] as const) {
    if (activity[field] !== undefined) Object.assign(merged, { [field]: activity[field] });
  }
  if (activity.prompt !== undefined) merged.promptLabel = activity.promptLabel;
  return merged;
}

/** Merge a delegating call into the row of one agent it names, or into the call's own row. */
function recordDelegation(
  subagents: Map<string, OverviewSubagent>,
  activity: DelegationActivity,
  call: RecordedCall,
  states: DelegationActivity['states'],
  target: string | undefined,
): void {
  const { event, index } = call;
  const id = JSON.stringify([
    event.attemptNo ?? null,
    target ? 'agent' : 'call',
    target ?? event.activityKey ?? event.sourceEventId ?? index,
  ]);
  const previous = subagents.get(id);
  const firstLaunch = isLaunch(event) && previous && !isLaunch(previous.sourceEvent);
  const merged = mergedDelegation(activity, previous, firstLaunch, states, target);
  const reply = replyOf(event) ?? previous?.reply;
  subagents.set(id, {
    key: id,
    activity: merged,
    sourceEvent: firstLaunch ? event : (previous?.sourceEvent ?? event),
    ...(previous ? { lastEvent: event } : {}),
    ...(reply ? { reply } : {}),
  });
}

/** Add an accepted delegating call to the row of each agent it names, or to its own row. */
function applyDelegation(
  subagents: Map<string, OverviewSubagent>,
  activity: DelegationActivity,
  call: RecordedCall,
): void {
  const { output } = call;
  const states = [...activity.states, ...recordedAgentStates(output)].filter((state) =>
    Boolean(state.id.trim()),
  );
  const targets = [
    ...new Set([
      ...activity.targets,
      ...recordedAgentTargets(output),
      ...states.map((state) => state.id),
    ]),
  ];
  const hasDetails =
    activity.description !== undefined ||
    activity.agentType !== undefined ||
    activity.model !== undefined ||
    activity.prompt !== undefined ||
    activity.background !== undefined;
  if (!targets.length && !states.length && !hasDetails) return;
  for (const target of targets.length ? targets : [undefined]) {
    recordDelegation(subagents, activity, call, states, target);
  }
}

/** Read only recorded task/agent data from the caller's selected turn and attempt. */
export function buildActivityOverview(events: AgentEvent[]): ActivityOverview {
  const taskList: TaskList = { tasks: new Map() };
  const subagents = new Map<string, OverviewSubagent>();

  for (const [index, event] of events.entries()) {
    if (event.kind !== 'tool_use') continue;
    const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
    if (!activity) continue;
    if (!accepted(event)) {
      recordFailedLaunch(subagents, activity, event, index);
      continue;
    }
    const call = recordedCall(event, index);

    if (activity.kind === 'tasks') {
      // Child checklists describe delegated work, not the primary agent's plan.
      if (event.parentToolUseId) continue;
      const full = !['taskcreate', 'taskupdate', 'taskget'].includes(call.key);
      if (full) applyTaskSnapshot(taskList, activity, call);
      else applyTaskPatches(taskList, call);
      continue;
    }

    applyDelegation(subagents, activity, call);
  }

  const { taskActivity } = taskList;
  return { ...(taskActivity ? { taskActivity } : {}), subagents: [...subagents.values()] };
}

const overviews = new WeakMap<AgentEvent[], ActivityOverview>();

/**
 * `buildActivityOverview` for a turn's event list, built once per list. A
 * stored turn keeps its list while the newest one streams, so finding the
 * subagent behind an older call does not read that turn again.
 */
export function turnActivityOverview(events: AgentEvent[]): ActivityOverview {
  let overview = overviews.get(events);
  if (!overview) {
    overview = buildActivityOverview(events);
    overviews.set(events, overview);
  }
  return overview;
}

function sameCall(left: ToolUseEvent, right: ToolUseEvent): boolean {
  return (
    left === right ||
    (left.id === right.id &&
      left.attemptNo === right.attemptNo &&
      left.sourceEventId === right.sourceEventId)
  );
}

/** The subagent a delegating call started, if that call is the one that started it. */
export function subagentStartedBy(
  overview: ActivityOverview,
  event: ToolUseEvent,
): OverviewSubagent | undefined {
  return overview.subagents.find(({ sourceEvent }) => sameCall(sourceEvent, event));
}

/** The recorded state of a delegated agent; never inferred from its transcript. */
export function subagentStatus(agent: OverviewSubagent): string | undefined {
  const state = agent.activity.states.at(-1)?.status;
  if (state) return state;
  const reply = agent.reply;
  if (reply?.state === 'received') return reply.status ?? 'completed';
  if (reply?.state === 'waiting') return 'running';
  if (reply?.state === 'failed' || reply?.state === 'cancelled') return reply.state;
  return undefined;
}

/**
 * What a delegated agent returned to the main agent: its delegation's reply,
 * or else, as Codex reports a finished agent's answer or its error, the
 * message of its last state that has one.
 */
export function subagentReturn(agent: OverviewSubagent): DelegationReply | undefined {
  const stateAnswer = agent.activity.states.findLast((state) => state.message);
  if (agent.reply || !stateAnswer) return agent.reply;
  return {
    state: stateAnswer.status === 'errored' ? 'failed' : 'received',
    text: stateAnswer.message,
  };
}

/** A top-level call that started a subagent, and the calls that subagent made after it. */
export interface SubagentLaunch {
  /** Indices of the subagent's calls, in the order they were recorded. */
  calls: number[];
  /** The subagent the call started, when its record says enough to show one. */
  agent?: OverviewSubagent;
}

/**
 * Where a transcript's subagent calls belong: under the call that started
 * their subagent. Keyed by the index of each top-level call that starts one.
 * A subagent's call names its owner, the starting call (Claude) or the thread
 * it started (Codex); a call whose owner is not a starting call earlier in
 * the same attempt stays where it was recorded.
 */
export function subagentLaunches(events: AgentEvent[]): Map<number, SubagentLaunch> {
  const launches = new Map<number, SubagentLaunch>();
  for (const [index, event] of events.entries()) {
    if (event.kind === 'tool_use' && !event.parentToolUseId && startsSubagent(event)) {
      launches.set(index, { calls: [] });
    }
  }
  if (!launches.size) return launches;
  const overview = turnActivityOverview(events);
  const owners = new Map<string, number>();
  const owner = (attemptNo: number | undefined, id: string) =>
    JSON.stringify([attemptNo ?? null, id]);
  for (const [index, launch] of launches) {
    const event = events[index] as ToolUseEvent;
    const agents = overview.subagents.filter(({ sourceEvent }) => sameCall(sourceEvent, event));
    launch.agent = agents[0];
    for (const id of [event.id, ...agents.flatMap(({ activity }) => activity.targets)]) {
      if (id && !owners.has(owner(event.attemptNo, id)))
        owners.set(owner(event.attemptNo, id), index);
    }
  }
  for (const [index, event] of events.entries()) {
    if (event.kind !== 'tool_use' || !event.parentToolUseId) continue;
    const launch = owners.get(owner(event.attemptNo, event.parentToolUseId));
    if (launch !== undefined && launch < index) launches.get(launch)?.calls.push(index);
  }
  return launches;
}
