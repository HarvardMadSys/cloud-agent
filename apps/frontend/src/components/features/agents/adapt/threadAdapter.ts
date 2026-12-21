// Adapts the conversation (Thread) API shape: the durable messages and the
// other turns' events that surround the turn being shown.

import type {
  AgentJobApi,
  AgentJobEventApi,
  AgentThreadApi,
  AgentThreadEventApi,
  AgentThreadMessageApi,
} from '@/lib/api/agents';
import { recordedResultUrl } from '../conversation/recordedTurnOutputs';
import type { AgentEvent, AgentHistoryTurn } from '../types';
import { attachedFiles } from './attachedFiles';
import { displayEvents } from './transcriptFold';
import { storedGoalTurn, toDisplayState } from './jobState';
import { mapThreadMessage } from './threadMessage';

/** Index a conversation once, rather than scanning its full log for each turn. */
export function groupByJob<T extends { job_id: string }>(rows: T[]): Map<string, T[]> {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const group = groups.get(row.job_id);
    if (group) group.push(row);
    else groups.set(row.job_id, [row]);
  }
  return groups;
}

export function sameRecords<T>(previous: T[], next: T[]): boolean {
  return (
    previous === next ||
    (previous.length === next.length && previous.every((row, index) => row === next[index]))
  );
}

/** Whether `next` holds every record of `previous`, in place, and possibly more after them. */
export function extendsRecords<T>(next: readonly T[], previous: readonly T[]): boolean {
  if (next === previous) return true;
  if (next.length < previous.length) return false;
  for (let index = 0; index < previous.length; index += 1) {
    if (next[index] !== previous[index]) return false;
  }
  return true;
}

export function displayHistoryTurn(
  job: AgentJobApi,
  messages: AgentThreadMessageApi[],
  events: AgentThreadEventApi[],
  historyLoading = false,
): AgentHistoryTurn {
  const goalTurn = storedGoalTurn(job);
  const attachments = attachedFiles(job);
  return {
    jobId: job.id,
    turnNo: job.turn_no,
    state: toDisplayState(job),
    // Only the server can prove the native session and host are forkable.
    forkable: job.native_fork_available === true,
    ...(job.native_fork_unavailable ? { forkUnavailable: job.native_fork_unavailable } : {}),
    ...(goalTurn ? { goalTurn } : {}),
    ...(attachments ? { attachments } : {}),
    messages: messages.map(mapThreadMessage),
    events: transcriptEvents(events, job, messages, historyLoading),
    startedAt: job.started_at,
    finishedAt: job.finished_at,
  };
}

function transcriptEvents(
  events: AgentJobEventApi[],
  job: AgentJobApi,
  messages: AgentThreadMessageApi[],
  historyLoading: boolean,
): AgentEvent[] {
  return transcriptRows(displayEvents(events, job), messages, historyLoading);
}

/** A turn's projected rows, as its transcript shows them while its history loads. */
export function transcriptRows(
  projected: AgentEvent[],
  messages: AgentThreadMessageApi[],
  historyLoading: boolean,
): AgentEvent[] {
  if (!historyLoading) return projected;
  // Event ids and durable-message ids do not identify each other. Do not let
  // the first partial reply suppress the remaining durable replies, or show
  // the same text twice while the ledger is incomplete.
  const hasReplies = messages.some((message) => message.role === 'assistant');
  const hasUsers = messages.some((message) => message.role === 'user');
  return projected.filter(
    (event) =>
      !(hasReplies && event.kind === 'message') && !(hasUsers && event.kind === 'user_message'),
  );
}

export type HistoryProjector = (
  jobs: AgentJobApi[],
  messages: Map<string, AgentThreadMessageApi[]>,
  threadEvents: AgentThreadEventApi[],
  historyLoading: boolean,
) => AgentHistoryTurn[];

type DisplayThreadMessage = ReturnType<typeof mapThreadMessage>;

/** The thread around one turn, as `AgentJob` carries it. */
interface ThreadProjection {
  threadMessages: DisplayThreadMessage[];
  historyTurns?: AgentHistoryTurn[];
  historyIncludesPrompt: boolean;
  publishedPrUrl: string | null;
}

interface ThreadSources {
  thread?: AgentThreadApi | null;
  threadEvents?: AgentThreadEventApi[];
  historyLoading: boolean;
  /** The conversation's facts, computed once per thread rather than per event. */
  facts?: ThreadFacts;
}

/** The job ids of the turns before this one, or null when the thread lists no turns. */
function priorJobIdsOf(thread: AgentThreadApi, currentTurn: number): Set<string> | null {
  if (!thread.jobs.length) return null;
  return new Set(
    thread.jobs
      .filter((threadJob) => threadJob.turn_no < currentTurn)
      .map((threadJob) => threadJob.id),
  );
}

function historyTurnsOf(
  historicalJobs: AgentJobApi[],
  messagesByJob: Map<string, AgentThreadMessageApi[]>,
  threadEvents: AgentThreadEventApi[],
  historyLoading: boolean,
  projectHistory?: HistoryProjector,
): AgentHistoryTurn[] {
  if (projectHistory) {
    return projectHistory(historicalJobs, messagesByJob, threadEvents, historyLoading);
  }
  const eventsByJob = groupByJob(threadEvents);
  return historicalJobs.map((threadJob) =>
    displayHistoryTurn(
      threadJob,
      messagesByJob.get(threadJob.id) ?? [],
      eventsByJob.get(threadJob.id) ?? [],
      historyLoading,
    ),
  );
}

/** Everything about the conversation that streamed events cannot change. */
export interface ThreadFacts {
  messagesByJob: Map<string, AgentThreadMessageApi[]>;
  priorMessages: DisplayThreadMessage[];
  historicalJobs: AgentJobApi[];
}

/** The jobs before `currentTurn`, and their messages, ready for every projection. */
export function threadFacts(
  job: AgentJobApi,
  thread: AgentThreadApi | null | undefined,
): ThreadFacts {
  const threadJobs = thread?.jobs ?? [];
  const threadMessages = thread?.messages ?? [];
  const currentTurn = job.turn_no;
  const priorJobIds = thread ? priorJobIdsOf(thread, currentTurn) : null;
  return {
    messagesByJob: groupByJob(threadMessages),
    priorMessages: threadMessages
      .filter((message) =>
        priorJobIds ? priorJobIds.has(message.job_id) : message.job_id !== job.id,
      )
      .map(mapThreadMessage),
    historicalJobs: threadJobs.filter(
      (threadJob) => threadJob.id !== job.id && threadJob.turn_no < currentTurn,
    ),
  };
}

/**
 * The newest pull request of the conversation this turn may link to.
 *
 * The page renders it as a link, so only a web address counts: a turn whose
 * record holds anything else (`javascript:`, an editor's scheme) has none.
 */
function publishedPrUrlOf(job: AgentJobApi, thread: AgentThreadApi | null | undefined) {
  const linkOf = (turn: AgentJobApi | undefined) =>
    recordedResultUrl(turn?.published_pr_url) ?? null;
  const threadPrJob = [...(thread?.jobs ?? [])].reverse().find(linkOf);
  return threadPrJob && threadPrJob.turn_no > job.turn_no
    ? linkOf(threadPrJob)
    : (linkOf(job) ?? linkOf(threadPrJob));
}

/** The other turns' messages and history, and this turn's own stored copy when it needs one. */
export function projectThread(
  job: AgentJobApi,
  events: AgentJobEventApi[],
  { thread, threadEvents, historyLoading, facts }: ThreadSources,
  projectHistory?: HistoryProjector,
): ThreadProjection {
  const { messagesByJob, priorMessages, historicalJobs } = facts ?? threadFacts(job, thread);
  const historyTurns =
    threadEvents === undefined
      ? undefined
      : historyTurnsOf(historicalJobs, messagesByJob, threadEvents, historyLoading, projectHistory);
  // A turn copied by fork has no events; its durable messages are the only
  // record of what it said. For a settled job whose event log carries no
  // message rows, render the thread's copy of the turn — prompt included, so
  // the turn keeps its chronology and the prompt card knows to stand down.
  const settled = job.state === 'succeeded' || job.state === 'failed' || job.state === 'cancelled';
  let ownMessages: DisplayThreadMessage[] = [];
  if (historyLoading || (settled && !events.some((event) => event.event_type === 'message'))) {
    ownMessages = (messagesByJob.get(job.id) ?? []).map(mapThreadMessage);
  }
  return {
    threadMessages: [...priorMessages, ...ownMessages],
    ...(historyTurns ? { historyTurns } : {}),
    historyIncludesPrompt: ownMessages.some((message) => message.role === 'user'),
    publishedPrUrl: publishedPrUrlOf(job, thread),
  };
}
