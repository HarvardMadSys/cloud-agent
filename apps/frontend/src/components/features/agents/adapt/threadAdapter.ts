import type {
  AgentJobApi,
  AgentJobEventApi,
  AgentThreadApi,
  AgentThreadEventApi,
  AgentThreadMessageApi,
} from '@/lib/api/agents';
import { isActiveJobState } from '../conversationJob';
import { recordedResultUrl } from '../recordedResultUrl';
import type { AgentEvent, AgentHistoryTurn, AgentJob } from '../types';
import { attachedFiles } from './attachedFiles';
import { startedUnderGoal } from './events';
import { displayEvents } from './transcriptFold';
import { storedGoalTurn, toDisplayState } from './jobState';
import { mapThreadMessage } from './threadMessage';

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

/** Whether `next` is `previous`, record for record, with possibly more after it. */
export function extendsRecords<T>(next: readonly T[], previous: readonly T[]): boolean {
  if (next === previous) return true;
  if (next.length < previous.length) return false;
  for (let index = 0; index < previous.length; index += 1) {
    if (next[index] !== previous[index]) return false;
  }
  return true;
}

/**
 * The turn's stored messages. An owner's turn has its log say whether its last run was told to end
 * with a goal report. Until that is read it may have been, and so may any turn that a fork copied,
 * since a copy has no log. A goal round's job says so itself.
 */
function storedMessages(
  job: AgentJobApi,
  messages: AgentThreadMessageApi[],
  events: AgentJobEventApi[],
  historyLoading: boolean,
): DisplayThreadMessage[] {
  if (messages.length === 0) return [];
  const mapped = messages.map(mapThreadMessage);
  if (job.turn_source === 'goal') return mapped;
  const lastRun = events.findLast((event) => startedUnderGoal(event) !== undefined);
  const underGoal = lastRun
    ? startedUnderGoal(lastRun)
    : historyLoading || Boolean(job.forked_from_job_id);
  if (!underGoal) return mapped;
  return mapped.map((message) =>
    message.role === 'assistant' ? { ...message, underGoal } : message,
  );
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
    forkable: job.native_fork_available === true,
    ...(job.native_fork_unavailable ? { forkUnavailable: job.native_fork_unavailable } : {}),
    ...(goalTurn ? { goalTurn } : {}),
    ...(attachments ? { attachments } : {}),
    messages: storedMessages(job, messages, events, historyLoading),
    events: transcriptRows(displayEvents(events, job), messages, historyLoading),
    startedAt: job.started_at,
    finishedAt: job.finished_at,
  };
}

/** A turn's rows, as its transcript shows them while its history loads. */
export function transcriptRows(
  projected: AgentEvent[],
  messages: AgentThreadMessageApi[],
  historyLoading: boolean,
): AgentEvent[] {
  if (!historyLoading) return projected;
  // Event ids and durable-message ids do not identify each other: neither let the first partial
  // reply hide the remaining durable ones, nor show the same text twice.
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
  /** Whether a turn's events are still being read. */
  isLoading: (job: AgentJobApi) => boolean,
) => AgentHistoryTurn[];

type DisplayThreadMessage = ReturnType<typeof mapThreadMessage>;

/** Everything about the conversation that streamed events cannot change. */
export interface ThreadFacts {
  messagesByJob: Map<string, AgentThreadMessageApi[]>;
  priorMessages: DisplayThreadMessage[];
  historicalJobs: AgentJobApi[];
  newestPullRequest?: { turnNo: number; url: string };
}

export function threadFacts(job: AgentJobApi, thread: AgentThreadApi): ThreadFacts {
  const historicalJobs = thread.jobs.filter((row) => row.turn_no < job.turn_no);
  const priorIds = new Set(historicalJobs.map((row) => row.id));
  const newest = thread.jobs.findLast((row) => recordedResultUrl(row.published_pr_url));
  return {
    messagesByJob: groupByJob(thread.messages),
    priorMessages: thread.messages
      .filter((message) => priorIds.has(message.job_id))
      .map(mapThreadMessage),
    historicalJobs,
    ...(newest?.published_pr_url
      ? { newestPullRequest: { turnNo: newest.turn_no, url: newest.published_pr_url } }
      : {}),
  };
}

/**
 * The newest pull request this turn may link to: a web address only, since the page renders it as
 * a link.
 */
function publishedPrUrlOf(job: AgentJobApi, facts: ThreadFacts | undefined): string | undefined {
  const newest = facts?.newestPullRequest;
  const own = recordedResultUrl(job.published_pr_url);
  return newest && (!own || newest.turnNo > job.turn_no) ? newest.url : own;
}

/**
 * Whether the shown turn draws its durable messages. A turn copied by fork has no events, so a
 * settled turn without a message does. An active one does only while its events are read and it has
 * replies to show: its prompt alone comes from its row, as it does once they are read.
 */
function showsStoredCopy(
  job: AgentJobApi,
  facts: ThreadFacts | undefined,
  events: AgentJobEventApi[],
  historyLoading: boolean,
): boolean {
  if (isActiveJobState(job.state)) {
    const stored = facts?.messagesByJob.get(job.id) ?? [];
    return historyLoading && stored.some((message) => message.role !== 'user' || message.mid_turn);
  }
  return historyLoading || !events.some((event) => event.event_type === 'message');
}

export function projectThread(
  job: AgentJobApi,
  facts: ThreadFacts | undefined,
  projectHistory: HistoryProjector,
  {
    events,
    threadEvents,
    historyLoading,
    readThroughTurn = 0,
  }: {
    events: AgentJobEventApi[];
    threadEvents?: AgentThreadEventApi[];
    historyLoading: boolean;
    readThroughTurn?: number;
  },
): Pick<AgentJob, 'threadMessages' | 'historyTurns' | 'historyIncludesPrompt' | 'prUrl'> {
  const {
    messagesByJob = new Map<string, AgentThreadMessageApi[]>(),
    priorMessages = [],
    historicalJobs = [],
  }: Partial<ThreadFacts> = facts ?? {};
  const ownMessages: DisplayThreadMessage[] = showsStoredCopy(job, facts, events, historyLoading)
    ? storedMessages(job, messagesByJob.get(job.id) ?? [], events, historyLoading)
    : [];
  const historyTurns =
    threadEvents &&
    projectHistory(
      historicalJobs,
      messagesByJob,
      threadEvents,
      (row) => historyLoading && row.turn_no > readThroughTurn,
    );
  return {
    threadMessages: [...priorMessages, ...ownMessages],
    ...(historyTurns ? { historyTurns } : {}),
    historyIncludesPrompt: ownMessages.some((message) => message.role === 'user'),
    prUrl: publishedPrUrlOf(job, facts),
  };
}
