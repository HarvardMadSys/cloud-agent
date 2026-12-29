import type { AgentJobApi, AgentThreadApi, AgentThreadMessageApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { isActiveJobState } from '../conversationJob';
import { recordedResultUrl } from '../recordedResultUrl';
import type { AgentEvent, AgentHistoryTurn, AgentJob } from '../types';
import { attachedFiles } from './attachedFiles';
import { storedGoalTurn, toDisplayState } from './jobState';
import { mapThreadMessage } from './threadMessage';
import { runsUnderGoal, turnRows } from './turnRows';

export function groupByJob<T extends { job_id: string }>(rows: T[]): Map<string, T[]> {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const group = groups.get(row.job_id);
    if (group) group.push(row);
    else groups.set(row.job_id, [row]);
  }
  return groups;
}

/**
 * The turn's stored messages. An owner's turn has its log say whether its last run was told to end
 * with a goal report. Until that is read it may have been, and so may any turn that a fork copied,
 * since a copy has no log. A goal round's job says so itself.
 */
function storedMessages(
  job: AgentJobApi,
  messages: AgentThreadMessageApi[],
  attempts: readonly AttemptLog[],
  loading: boolean,
): DisplayThreadMessage[] {
  if (messages.length === 0) return [];
  const mapped = messages.map(mapThreadMessage);
  if (job.turn_source === 'goal') return mapped;
  const underGoal =
    attempts.map(runsUnderGoal).findLast((said) => said !== undefined) ??
    (loading || Boolean(job.forked_from_job_id));
  if (!underGoal) return mapped;
  return mapped.map((message) =>
    message.role === 'assistant' ? { ...message, underGoal } : message,
  );
}

export function displayHistoryTurn(
  job: AgentJobApi,
  messages: AgentThreadMessageApi[],
  attempts: readonly AttemptLog[],
  loading = false,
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
    messages: storedMessages(job, messages, attempts, loading),
    events: transcriptRows(turnRows(attempts, job), messages, loading),
    startedAt: job.started_at,
    finishedAt: job.finished_at,
  };
}

/** A turn's rows, as its transcript shows them while the turn is `loading`. */
export function transcriptRows(
  projected: AgentEvent[],
  messages: AgentThreadMessageApi[],
  loading: boolean,
): AgentEvent[] {
  if (!loading) return projected;
  // Nothing says which stored message a text is: neither let the first replies that are read hide
  // the remaining stored ones, nor show the same text twice.
  const hasReplies = messages.some((message) => message.role === 'assistant');
  const hasUsers = messages.some((message) => message.role === 'user');
  return projected.filter(
    (event) =>
      !(hasReplies && event.kind === 'message') && !(hasUsers && event.kind === 'user_message'),
  );
}

type DisplayThreadMessage = ReturnType<typeof mapThreadMessage>;

/** Everything about the conversation that a turn's stream cannot change. */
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

/** Whether the main agent wrote anything in the turn. */
function hasReply(attempts: readonly AttemptLog[]): boolean {
  return attempts.some(({ spans }) =>
    spans.some((span) => span.kind === 'text' && span.agent === null),
  );
}

/**
 * Whether the shown turn draws its stored messages. A turn copied by fork has no trajectory, so a
 * settled turn without a reply does. An active one does only while it is read and it has replies to
 * show: its prompt alone comes from its row, as it does once it is read.
 */
function showsStoredCopy(
  job: AgentJobApi,
  facts: ThreadFacts | undefined,
  attempts: readonly AttemptLog[],
  loading: boolean,
): boolean {
  if (isActiveJobState(job.state)) {
    const stored = facts?.messagesByJob.get(job.id) ?? [];
    return loading && stored.some((message) => message.role !== 'user' || message.mid_turn);
  }
  return loading || !hasReply(attempts);
}

export function projectThread(
  job: AgentJobApi,
  facts: ThreadFacts | undefined,
  attempts: readonly AttemptLog[],
  loading: boolean,
): Pick<AgentJob, 'threadMessages' | 'historyIncludesPrompt' | 'prUrl'> {
  const ownMessages: DisplayThreadMessage[] = showsStoredCopy(job, facts, attempts, loading)
    ? storedMessages(job, facts?.messagesByJob.get(job.id) ?? [], attempts, loading)
    : [];
  return {
    threadMessages: [...(facts?.priorMessages ?? []), ...ownMessages],
    historyIncludesPrompt: ownMessages.some((message) => message.role === 'user'),
    prUrl: publishedPrUrlOf(job, facts),
  };
}
