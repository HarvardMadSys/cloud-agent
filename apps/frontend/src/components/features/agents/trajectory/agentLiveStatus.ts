import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { toDisplayEvent } from '../adapt/events';
import type { AgentEvent } from '../types';
import { asRecord } from './payload';
import { projectProtocolEvents, rawNotification } from './trajectoryProtocol';

/** The notes this module infers. `LiveAgentStatus` says each in the reader's language. */
export type LiveNote = 'Running tool call' | 'Waiting for LLM response' | 'Receiving LLM response';

/** How much of a running call's output is kept: more than the few lines shown. */
const OUTPUT_TAIL_CHARS = 2000;

/** The call a running status names. */
export interface LiveTool {
  /** The call as its transcript row reads it; `at` is when it was recorded as started. */
  call: Extract<AgentEvent, { kind: 'tool_use' }>;
  /**
   * The end of what the call has printed so far. Only a runtime that reports
   * output while a call runs gives one: Codex, for its commands.
   */
  output?: string;
}

/**
 * How far the live attempt has got: its sandbox still being set up, its agent
 * at work, or its agent's turn over (`SETTLING_PHASES`) while the platform has
 * yet to end the attempt. Like the status, a settled attempt stays settled.
 */
export type LiveStage = 'setup' | 'agent' | 'settled';

export interface AgentLiveStatus {
  note: LiveNote;
  /** Recorded boundary that began the current visible activity, when known. */
  startedAt?: string;
  /** While a call runs, the most recently started one still running. */
  tool?: LiveTool;
}

type LiveJob = Pick<AgentJobApi, 'id' | 'state' | 'current_attempt_id'>;

/**
 * The live attempt's status, read one projected event at a time, so that a
 * running turn can read only the events it has appended since.
 */
interface LiveStatusReader {
  /** Whether the event is the live attempt's: only those are read. */
  reads(event: AgentJobEventApi): boolean;
  read(event: AgentJobEventApi): void;
  status(): AgentLiveStatus | undefined;
  stage(): LiveStage;
}

/** A reader of the live attempt's events, or null when the job has no live attempt. */
export function liveStatusReader(job: LiveJob): LiveStatusReader | null {
  if (job.state !== 'running' || job.current_attempt_id == null) return null;
  const attemptId = job.current_attempt_id;
  const pendingTools: PendingTools = new Map();
  const activity: Activity = { response: undefined, settled: false, begun: false };
  let status: AgentLiveStatus | undefined;
  return {
    reads: (event) =>
      event.attempt_id === attemptId && (!('job_id' in event) || event.job_id === job.id),
    read: (event) => {
      // Cancellation drains the runtime stream; those late records cannot
      // make a stopped turn appear active again.
      if (activity.settled) return;
      readActivity(event, pendingTools, activity);
      // Time the visible activity, not every progress record. Parallel calls and
      // streaming deltas cannot restart an interval that is still in progress.
      const note =
        pendingTools.size > 0
          ? 'Running tool call'
          : activity.response === 'waiting'
            ? 'Waiting for LLM response'
            : activity.response === 'streaming'
              ? 'Receiving LLM response'
              : undefined;
      if (note !== status?.note) {
        const startedAt =
          event.created_at && Number.isFinite(Date.parse(event.created_at))
            ? event.created_at
            : undefined;
        status = note ? { note, ...(startedAt ? { startedAt } : {}) } : undefined;
      }
      // The call named is the newest still running; a new status only when it
      // or its output changed, so an unchanged one keeps its identity.
      const tool = [...pendingTools.values()].at(-1);
      if (status && tool !== status.tool) {
        const { note: current, startedAt } = status;
        status = { note: current, ...(startedAt ? { startedAt } : {}), ...(tool ? { tool } : {}) };
      }
    },
    status: () => status,
    stage: () => (activity.settled ? 'settled' : activity.begun ? 'agent' : 'setup'),
  };
}

/** The calls still running, by call identity, in the order they started. */
type PendingTools = Map<string, LiveTool>;

/** A call as its transcript row reads it. */
function callRow(event: AgentJobEventApi): LiveTool['call'] {
  const row = toDisplayEvent(event);
  return row?.kind === 'tool_use' ? row : { kind: 'tool_use', tool: '', detail: '' };
}

/** A running call's output with `text` appended, keeping only its end. */
function withOutput(tool: LiveTool, text: string): LiveTool {
  const output = `${tool.output ?? ''}${text}`;
  return { ...tool, output: output.slice(-OUTPUT_TAIL_CHARS) };
}

interface Activity {
  response: 'waiting' | 'streaming' | undefined;
  settled: boolean;
  /** The sandbox is ready or the agent has recorded something: setup is over. */
  begun: boolean;
}

/** The milestones after which the sandbox is ready and the agent starts. */
const BEGINNING_PHASES = ['workspace_ready', 'turn_started', 'init', 'system', 'api_retry'];

const SETTLING_PHASES = [
  'result',
  'cancelled_by_owner',
  'workspace_finalizing',
  'shared_workspace_settled',
];

/** A call's record: it starts running, or it was recorded already finished. */
function readCall(
  event: AgentJobEventApi,
  payload: Record<string, unknown>,
  pendingTools: PendingTools,
) {
  const key =
    typeof payload.id === 'string' && payload.id ? `id:${payload.id}` : `event:${event.id}`;
  // Some runtimes record the finished call with its result inline.
  const finished =
    typeof payload.exit_code === 'number' ||
    ['completed', 'failed', 'cancelled'].includes(String(payload.native_tool_status)) ||
    ['completed', 'failed', 'error', 'success', 'succeeded'].includes(String(payload.status));
  if (finished) pendingTools.delete(key);
  // A call recorded again keeps the start it was first recorded with.
  else if (!pendingTools.has(key)) pendingTools.set(key, { call: callRow(event) });
}

/** What a running command printed so far (`trajectoryProtocol`), added to its call. */
function readOutput(payload: Record<string, unknown>, pendingTools: PendingTools) {
  const key = `id:${String(payload.tool_use_id)}`;
  const tool = pendingTools.get(key);
  if (tool && typeof payload.text === 'string')
    pendingTools.set(key, withOutput(tool, payload.text));
}

/** The records of the agent's own work. */
const AGENT_RECORDS = ['tool_use', 'tool_result', 'tool_output', 'message', 'thinking'];

function readActivity(event: AgentJobEventApi, pendingTools: PendingTools, activity: Activity) {
  const payload = asRecord(event.payload);
  if (AGENT_RECORDS.includes(event.event_type)) activity.begun = true;
  if (event.event_type === 'tool_use') {
    readCall(event, payload, pendingTools);
    activity.response = 'waiting';
  } else if (event.event_type === 'tool_result') {
    if (typeof payload.tool_use_id === 'string' && payload.tool_use_id) {
      pendingTools.delete(`id:${payload.tool_use_id}`);
    }
    activity.response = 'waiting';
  } else if (event.event_type === 'tool_output') {
    readOutput(payload, pendingTools);
  } else if (event.event_type === 'message') {
    activity.response = ['started', 'delta', 'snapshot', 'reset'].includes(
      String(payload.stream_state),
    )
      ? 'streaming'
      : 'waiting';
  } else if (event.event_type === 'thinking') {
    activity.response = 'waiting';
  } else {
    readBoundary(event, payload, pendingTools, activity);
  }
}

function readBoundary(
  event: AgentJobEventApi,
  payload: Record<string, unknown>,
  pendingTools: PendingTools,
  activity: Activity,
) {
  if (event.event_type === 'lifecycle') {
    const phase = String(payload.phase);
    if (BEGINNING_PHASES.includes(phase)) activity.begun = true;
    if (phase === 'turn_started' || phase === 'init' || phase === 'system' || phase === 'api_retry')
      activity.response = 'waiting';
    if (SETTLING_PHASES.includes(phase)) {
      pendingTools.clear();
      activity.response = undefined;
      activity.settled = true;
    }
  } else if (event.event_type === 'raw') {
    const notification = rawNotification(event);
    if (notification?.method === 'turn/started') {
      activity.begun = true;
      activity.response = 'waiting';
    }
    if (notification?.method === 'turn/completed') {
      pendingTools.clear();
      activity.response = undefined;
      activity.settled = true;
    }
  } else if (event.event_type === 'attempt_superseded' || event.event_type === 'error') {
    pendingTools.clear();
    activity.response = undefined;
    activity.settled = event.event_type === 'attempt_superseded';
  }
}

/** Infer current activity and its start from the live attempt's recorded boundaries. */
export function agentLiveStatus(
  job: LiveJob,
  events: AgentJobEventApi[],
): AgentLiveStatus | undefined {
  const reader = liveStatusReader(job);
  if (!reader) return undefined;
  for (const event of projectProtocolEvents(events.filter(reader.reads))) reader.read(event);
  return reader.status();
}
