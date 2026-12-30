import {
  applyTaskPatches,
  applyTaskSnapshot,
  type RecordedCall,
  type TaskList,
} from './activityOverviewTasks';
import {
  parseToolActivity,
  recordedAgentStates,
  recordedAgentTargets,
  recordedDelegationReply,
  toolKey,
  type DelegationReply,
  type ToolActivity,
} from './toolActivity';
import type { AgentEvent, ToolUseEvent } from '../types';

type TaskActivity = Extract<ToolActivity, { kind: 'tasks' }>;
type DelegationActivity = Extract<ToolActivity, { kind: 'delegation' }>;

export interface OverviewSubagent {
  key: string;
  activity: DelegationActivity;
  sourceEvent: ToolUseEvent;
  reply?: DelegationReply;
}

export interface ActivityOverview {
  taskActivity?: TaskActivity;
  subagents: OverviewSubagent[];
}

function isLaunch(event: ToolUseEvent): boolean {
  return ['agent', 'task', 'spawn_agent'].includes(toolKey(event.tool));
}

/** The runtime's own delegation, not an MCP tool that shares its name. */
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

function accepted({ resultState }: ToolUseEvent): boolean {
  return resultState !== 'failed' && resultState !== 'cancelled';
}

function recordedCall(event: ToolUseEvent): RecordedCall {
  const answered = event.resultState !== 'waiting' && event.resultState !== 'not_recorded';
  return {
    event,
    key: toolKey(event.tool),
    output: answered ? event.output?.join('\n') : undefined,
    structuredOutput: answered ? event.structuredOutput : undefined,
  };
}

/** What names a row: the agent it is known to be, or else the call. */
function subagentKey({ attemptNo, spanId }: ToolUseEvent, target?: string): string {
  return JSON.stringify([attemptNo ?? null, target ? 'agent' : 'call', target ?? spanId ?? null]);
}

function recordFailedLaunch(
  subagents: Map<string, OverviewSubagent>,
  activity: ToolActivity,
  event: ToolUseEvent,
): void {
  // It claims no agent identity or state, so it cannot change another row.
  if (activity.kind === 'delegation' && isLaunch(event)) {
    const id = subagentKey(event);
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

function recordDelegation(
  subagents: Map<string, OverviewSubagent>,
  activity: DelegationActivity,
  call: RecordedCall,
  states: DelegationActivity['states'],
  target: string | undefined,
): void {
  const { event } = call;
  const id = subagentKey(event, target);
  const previous = subagents.get(id);
  const firstLaunch = isLaunch(event) && previous && !isLaunch(previous.sourceEvent);
  const merged = mergedDelegation(activity, previous, firstLaunch, states, target);
  const reply = replyOf(event) ?? previous?.reply;
  subagents.set(id, {
    key: id,
    activity: merged,
    sourceEvent: firstLaunch ? event : (previous?.sourceEvent ?? event),
    ...(reply ? { reply } : {}),
  });
}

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

export function buildActivityOverview(events: AgentEvent[]): ActivityOverview {
  const taskList: TaskList = { tasks: new Map() };
  const subagents = new Map<string, OverviewSubagent>();

  for (const event of events) {
    if (event.kind !== 'tool_use') continue;
    const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
    if (!activity) continue;
    if (!accepted(event)) {
      recordFailedLaunch(subagents, activity, event);
      continue;
    }
    const call = recordedCall(event);

    if (activity.kind === 'tasks') {
      // Child checklists describe delegated work, not the primary agent's plan.
      if (event.starter) continue;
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

interface Reading {
  /** The calls of the list: all that `buildActivityOverview` reads. */
  calls: ToolUseEvent[];
  overview: ActivityOverview;
}

/**
 * The last readings by their first call. There are two, since the page lists the newest turn whole
 * and without the rows an open subagent pane shows. The one asked for last comes last, and a new
 * one takes the place of the other: while a subagent's calls arrive, the list without them stays.
 */
const readings = new WeakMap<ToolUseEvent, Reading[]>();

/** What a list without calls shows. */
const NO_ACTIVITY: ActivityOverview = { subagents: [] };

function readOverview(events: AgentEvent[]): ActivityOverview {
  const calls = events.filter((event) => event.kind === 'tool_use');
  if (calls.length === 0) return NO_ACTIVITY;
  const [first] = calls;
  const kept = readings.get(first) ?? [];
  const same = kept.find(
    (reading) =>
      reading.calls.length === calls.length &&
      reading.calls.every((item, at) => item === calls[at]),
  );
  const reading = same ?? { calls, overview: buildActivityOverview(events) };
  readings.set(first, [...kept.filter((other) => other !== reading).slice(-1), reading]);
  return reading.overview;
}

/**
 * Built once per list, as a stored turn keeps its list while the newest one streams, and kept
 * while a new list has the same calls: text streams far more often than a call changes.
 */
export function turnActivityOverview(events: AgentEvent[]): ActivityOverview {
  let overview = overviews.get(events);
  if (!overview) {
    overview = readOverview(events);
    overviews.set(events, overview);
  }
  return overview;
}

export function subagentStartedBy(
  overview: ActivityOverview,
  event: ToolUseEvent,
): OverviewSubagent | undefined {
  return overview.subagents.find(({ sourceEvent }) => sourceEvent.spanId === event.spanId);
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
 * How long the agent worked, once that is recorded. The start of a background or Codex agent
 * returns at once, so its call's own time is not the agent's.
 */
export function subagentDurationMs({ reply, sourceEvent }: OverviewSubagent): number | undefined {
  if (reply?.state === 'background') return sourceEvent.backgroundMs;
  return reply && sourceEvent.durationMs;
}

const SUBAGENT_AT_WORK = new Set([
  'pending',
  'pendingInit',
  'pending_init',
  'in_progress',
  'running',
]);

/** Whether its last recorded state is that it has yet to end. */
export function subagentAtWork(agent: OverviewSubagent): boolean {
  return SUBAGENT_AT_WORK.has(subagentStatus(agent) ?? '');
}

/**
 * The place in a delegated agent's `events` of its last message, or -1 until
 * the agent is recorded to have ended, however it ended.
 */
export function subagentFinalMessage(
  agent: OverviewSubagent,
  events: readonly AgentEvent[],
): number {
  if (subagentStatus(agent) === undefined || subagentAtWork(agent)) return -1;
  return events.findLastIndex((event) => event.kind === 'message');
}

/**
 * The delegation's reply, or else the message of its last state that has one, which is how Codex
 * reports a finished agent's answer or error.
 */
export function subagentReturn(agent: OverviewSubagent): DelegationReply | undefined {
  const stateAnswer = agent.activity.states.findLast((state) => state.message);
  if (agent.reply || !stateAnswer) return agent.reply;
  return {
    state: stateAnswer.status === 'errored' ? 'failed' : 'received',
    text: stateAnswer.message,
  };
}

export interface SubagentLaunch {
  calls: number[];
  agent?: OverviewSubagent;
}

/** Whether a subagent's thread made the call, where the runtime has threads (Codex). */
export function isThreadOf(agent: OverviewSubagent, call: ToolUseEvent): boolean {
  return (
    call.thread !== undefined &&
    call.attemptNo === agent.sourceEvent.attemptNo &&
    agent.activity.targets.includes(call.thread)
  );
}

/**
 * Where a transcript's subagent calls belong, keyed by the index of each top-level call that
 * starts a subagent. A call whose subagent none of these started stays where it was recorded.
 */
export function subagentLaunches(events: AgentEvent[]): Map<number, SubagentLaunch> {
  const { subagents } = turnActivityOverview(events);
  const launches = new Map<number, SubagentLaunch>();
  const byCall = new Map<string | undefined, SubagentLaunch>();
  for (const [index, event] of events.entries()) {
    if (event.kind !== 'tool_use') continue;
    if (!event.starter) {
      if (!startsSubagent(event)) continue;
      const agent = subagents.find(({ sourceEvent }) => sourceEvent.spanId === event.spanId);
      const launch: SubagentLaunch = { calls: [], agent };
      launches.set(index, launch);
      byCall.set(event.spanId, launch);
      continue;
    }
    const launch =
      byCall.get(event.starter) ??
      byCall.get(subagents.find((agent) => isThreadOf(agent, event))?.sourceEvent.spanId);
    launch?.calls.push(index);
  }
  return launches;
}
