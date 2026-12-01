import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { projectProtocolEvents, rawNotification, record } from './trajectoryProtocol';

export interface AgentLiveStatus {
  note: string;
  /** Recorded boundary that began the current visible activity, when known. */
  startedAt?: string;
}

type LiveJob = Pick<AgentJobApi, 'id' | 'state' | 'current_attempt_id'>;

/**
 * The live attempt's status, read one projected event at a time, so that a
 * running turn can read only the events it has appended since.
 */
export interface LiveStatusReader {
  /** Whether the event is the live attempt's: only those are read. */
  reads(event: AgentJobEventApi): boolean;
  read(event: AgentJobEventApi): void;
  status(): AgentLiveStatus | undefined;
}

/** A reader of the live attempt's events, or null when the job has no live attempt. */
export function liveStatusReader(job: LiveJob): LiveStatusReader | null {
  if (job.state !== 'running' || job.current_attempt_id == null) return null;
  const attemptId = job.current_attempt_id;
  const pendingTools = new Set<string>();
  const activity: Activity = { response: undefined, settled: false };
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
    },
    status: () => status,
  };
}

interface Activity {
  response: 'waiting' | 'streaming' | undefined;
  settled: boolean;
}

const SETTLING_PHASES = [
  'result',
  'cancelled_by_owner',
  'workspace_finalizing',
  'shared_workspace_settled',
  'publishing',
  'shared_snapshot_publishing',
];

function readActivity(event: AgentJobEventApi, pendingTools: Set<string>, activity: Activity) {
  const payload = record(event.payload);
  if (event.event_type === 'tool_use') {
    const key =
      typeof payload.id === 'string' && payload.id ? `id:${payload.id}` : `event:${event.id}`;
    // Some runtimes record the finished call with its result inline.
    const finished =
      typeof payload.exit_code === 'number' ||
      ['completed', 'failed', 'cancelled'].includes(String(payload.native_tool_status)) ||
      ['completed', 'failed', 'error', 'success', 'succeeded'].includes(String(payload.status));
    if (finished) pendingTools.delete(key);
    else pendingTools.add(key);
    activity.response = 'waiting';
  } else if (event.event_type === 'tool_result') {
    if (typeof payload.tool_use_id === 'string' && payload.tool_use_id) {
      pendingTools.delete(`id:${payload.tool_use_id}`);
    } else if (pendingTools.size === 1) {
      // An id-less legacy result can settle only an unambiguous single call.
      pendingTools.clear();
    }
    activity.response = 'waiting';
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
  pendingTools: Set<string>,
  activity: Activity,
) {
  if (event.event_type === 'lifecycle') {
    const phase = String(payload.phase);
    if (phase === 'turn_started' || phase === 'init' || phase === 'system' || phase === 'api_retry')
      activity.response = 'waiting';
    if (SETTLING_PHASES.includes(phase)) {
      pendingTools.clear();
      activity.response = undefined;
      activity.settled = true;
    }
  } else if (event.event_type === 'raw') {
    const notification = rawNotification(event);
    if (notification?.method === 'turn/started') activity.response = 'waiting';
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
