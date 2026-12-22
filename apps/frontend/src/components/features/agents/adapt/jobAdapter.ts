import type {
  AgentJobApi,
  AgentJobEventApi,
  AgentThreadApi,
  AgentThreadEventApi,
  AgentThreadMessageApi,
} from '@/lib/api/agents';
import { isRecord } from '../trajectory/payload';
import type { AgentAttempt, AgentEvent, AgentHistoryTurn, AgentJob } from '../types';
import {
  workspaceGitProjection,
  type WorkspaceGitOptions,
} from '../workspace/workspaceGitMetadata';
import { promptTitle, recordedJob } from './recordedJob';
import { toAttemptTelemetry } from './resources';
import {
  displayHistoryTurn,
  extendsRecords,
  groupByJob,
  projectThread,
  sameRecords,
  threadFacts,
  transcriptRows,
  type HistoryProjector,
  type ThreadFacts,
} from './threadAdapter';
import { createTurnLogProjector, type TurnLog } from './turnLog';

interface AdaptOptions extends WorkspaceGitOptions {
  events?: AgentJobEventApi[];
  threadEvents?: AgentThreadEventApi[];
  historyLoading?: boolean;
  /**
   * The last turn whose events are all in `threadEvents` while `historyLoading`: earlier turns are
   * drawn from their events, not from the stored previews of their messages.
   */
  readThroughTurn?: number;
  thread?: AgentThreadApi | null;
}

/**
 * A projection cache owned by one mounted conversation. Stored rows are immutable: live appends
 * keep their references, and a changed row, message or event rebuilds its turn.
 */
export function createDisplayJobAdapter(): (job: AgentJobApi, options?: AdaptOptions) => AgentJob {
  type CachedTurn = {
    job: AgentJobApi;
    messages: AgentThreadMessageApi[];
    events: AgentThreadEventApi[];
    historyLoading: boolean;
    turn: AgentHistoryTurn;
  };
  let scope: string | undefined;
  let cached = new Map<string, CachedTurn>();
  let history: AgentHistoryTurn[] = [];
  let grouped: {
    turns: string;
    events: AgentThreadEventApi[];
    groups: Map<string, AgentThreadEventApi[]>;
  } = { turns: '', events: [], groups: new Map() };
  const groupHistory = (jobs: AgentJobApi[], threadEvents: AgentThreadEventApi[]) => {
    const ids = new Set(jobs.map((job) => job.id));
    const turns = [...ids].join('\n');
    if (turns !== grouped.turns || !extendsRecords(threadEvents, grouped.events)) {
      grouped = {
        turns,
        events: threadEvents,
        groups: groupByJob(threadEvents.filter((event) => ids.has(event.job_id))),
      };
      return grouped.groups;
    }
    const groups = new Map(grouped.groups);
    for (const event of threadEvents.slice(grouped.events.length)) {
      if (ids.has(event.job_id)) {
        groups.set(event.job_id, [...(groups.get(event.job_id) ?? []), event]);
      }
    }
    grouped = { turns, events: threadEvents, groups };
    return groups;
  };
  const projectHistory: HistoryProjector = (jobs, messages, threadEvents, isLoading) => {
    const events = groupHistory(jobs, threadEvents);
    const nextCache = new Map<string, CachedTurn>();
    const nextHistory = jobs.map((job) => {
      const jobMessages = messages.get(job.id) ?? [];
      const jobEvents = events.get(job.id) ?? [];
      const historyLoading = isLoading(job);
      let entry = cached.get(job.id);
      if (
        entry?.job !== job ||
        entry.historyLoading !== historyLoading ||
        !sameRecords(entry.messages, jobMessages) ||
        !sameRecords(entry.events, jobEvents)
      ) {
        entry = {
          job,
          messages: jobMessages,
          events: jobEvents,
          historyLoading,
          turn: displayHistoryTurn(job, jobMessages, jobEvents, historyLoading),
        };
      }
      nextCache.set(job.id, entry);
      return entry.turn;
    });
    cached = nextCache;
    if (!sameRecords(history, nextHistory)) history = nextHistory;
    return history;
  };
  const projectLog = createTurnLogProjector();
  let live: { jobId: string; rows: AgentEvent[] } = { jobId: '', rows: [] };
  let held: { jobId: string; thread: AgentThreadApi; facts: ThreadFacts } | undefined;
  const factsOf = (job: AgentJobApi, thread: AgentThreadApi) => {
    if (held?.jobId !== job.id || held.thread !== thread) {
      held = { jobId: job.id, thread, facts: threadFacts(job, thread) };
    }
    return held.facts;
  };
  return (job, options = {}) => {
    const nextScope = options.thread?.thread_id ?? job.thread_id;
    if (scope !== nextScope || options.threadEvents === undefined) {
      cached.clear();
      history = [];
      grouped = { turns: '', events: [], groups: new Map() };
      scope = nextScope;
      held = undefined;
    }
    const log = projectLog(job, options.events ?? []);
    const facts = options.thread ? factsOf(job, options.thread) : undefined;
    const adapted = adaptJob(job, options, projectHistory, log, facts);
    const events =
      live.jobId === job.id ? keepUnchangedRows(live.rows, adapted.events) : adapted.events;
    live = { jobId: job.id, rows: events };
    return { ...adapted, events };
  };
}

export function toDisplayJob(job: AgentJobApi, options?: AdaptOptions): AgentJob {
  return createDisplayJobAdapter()(job, options);
}

/**
 * `next`, keeping the earlier object of each row that reads the same, so it is not rendered again.
 * Rows are only appended or replaced in place, so a row's place identifies it.
 */
function keepUnchangedRows(previous: AgentEvent[], next: AgentEvent[]): AgentEvent[] {
  if (previous === next) return previous;
  let reused = 0;
  const rows = next.map((row, index) => {
    const earlier = previous[index];
    if (earlier === undefined || (earlier !== row && !sameRow(earlier, row))) return row;
    reused += 1;
    return earlier;
  });
  return reused === next.length && next.length === previous.length ? previous : rows;
}

function sameRow(left: AgentEvent, right: AgentEvent): boolean {
  const leftRecord = left as unknown as Record<string, unknown>;
  const rightRecord = right as unknown as Record<string, unknown>;
  let fields = 0;
  for (const key in leftRecord) {
    fields += 1;
    if (!Object.hasOwn(rightRecord, key)) return false;
    const value = leftRecord[key];
    if (value !== rightRecord[key] && !sameValue(value, rightRecord[key])) return false;
  }
  for (const key in rightRecord) if (Object.hasOwn(rightRecord, key)) fields -= 1;
  return fields === 0;
}

function sameValue(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) {
    return (
      Array.isArray(left) &&
      Array.isArray(right) &&
      left.length === right.length &&
      left.every((item, index) => sameValue(item, right[index]))
    );
  }
  if (!isRecord(left) || !isRecord(right)) return false;
  const keys = Object.keys(left);
  return (
    keys.length === Object.keys(right).length &&
    keys.every((key) => Object.hasOwn(right, key) && sameValue(left[key], right[key]))
  );
}

function liveFields({
  liveStatus: status,
  liveStage,
}: TurnLog): Pick<AgentJob, 'liveNote' | 'liveNoteStartedAt' | 'liveTool' | 'liveStage'> {
  return {
    liveNote: status?.note,
    liveNoteStartedAt: status?.startedAt,
    ...(status?.tool ? { liveTool: status.tool } : {}),
    ...(liveStage ? { liveStage } : {}),
  };
}

function adaptJob(
  job: AgentJobApi,
  options: AdaptOptions,
  projectHistory: HistoryProjector,
  log: TurnLog,
  facts: ThreadFacts | undefined,
): AgentJob {
  const historyLoading = options.historyLoading === true;
  const thread = projectThread(job, facts, projectHistory, {
    events: options.events ?? [],
    threadEvents: options.threadEvents,
    historyLoading,
    readThroughTurn: options.readThroughTurn,
  });
  const source = options.thread?.forked_from;

  return {
    ...recordedJob(job),
    title: job.title ?? options.thread?.title ?? promptTitle(job),
    ...projectAttempts(job, log),
    events: transcriptRows(log.rows, facts?.messagesByJob.get(job.id) ?? [], historyLoading),
    ...liveFields(log),
    ...workspaceGitProjection(options),
    ...(source ? { forkedFrom: { jobId: source.job_id, title: source.title } } : {}),
    ...thread,
  };
}

function projectAttempts(
  job: AgentJobApi,
  { attemptIds, supersededIds }: TurnLog,
): Pick<AgentJob, 'attempts' | 'currentAttemptNo'> {
  const recorded = new Map(job.attempt_telemetry.map((attempt) => [attempt.attempt_id, attempt]));
  const attempts = attemptIds.map((id, index): AgentAttempt => {
    const telemetry = recorded.get(id);
    const superseded = supersededIds.has(id);
    return {
      id,
      no: index + 1,
      status: superseded ? 'superseded' : job.state === 'running' ? 'live' : 'finished',
      // Supersession alone does not prove a retry: a lost retained session can fail without a
      // replacement.
      note: superseded
        ? `This run was interrupted.${index < attemptIds.length - 1 ? ' Another run started.' : ''}`
        : undefined,
      ...(telemetry ? { telemetry: toAttemptTelemetry(telemetry) } : {}),
    };
  });
  return {
    attempts,
    currentAttemptNo: attempts.find(({ id }) => id === job.current_attempt_id)?.no,
  };
}
