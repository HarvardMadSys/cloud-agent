import type { AgentJobApi, AgentThreadApi, AgentThreadMessageApi } from '@/lib/api/agents';
import { promptTitle } from '@/lib/cutText';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { attemptsOf, NO_TRAJECTORY, type Trajectory } from '@/lib/trajectory/trajectory';
import type { AgentAttempt, AgentEvent, AgentHistoryTurn, AgentJob } from '../types';
import { liveStatusOf } from '../trajectory/liveStatus';
import {
  workspaceGitProjection,
  type WorkspaceGitOptions,
} from '../workspace/workspaceGitMetadata';
import { recordedJob } from './recordedJob';
import {
  displayHistoryTurn,
  projectThread,
  threadFacts,
  transcriptRows,
  type ThreadFacts,
} from './threadAdapter';
import { turnRows } from './turnRows';

interface AdaptOptions extends WorkspaceGitOptions {
  trajectory?: Trajectory;
  thread?: AgentThreadApi | null;
  /** Whether a turn's trajectory is still being read: meanwhile its stored messages show too. */
  isLoading?: (job: AgentJobApi) => boolean;
}

interface CachedTurn {
  job: AgentJobApi;
  messages: AgentThreadMessageApi[];
  attempts: readonly AttemptLog[];
  loading: boolean;
  turn: AgentHistoryTurn;
}

const sameItems = <T>(left: readonly T[], right: readonly T[]) =>
  left === right || (left.length === right.length && left.every((item, at) => item === right[at]));

/**
 * What one mounted conversation shows of its job rows and its trajectory. What is stored is never
 * changed in place, so an earlier turn is made again only when something of it is new.
 */
export function createDisplayJobAdapter(): (job: AgentJobApi, options?: AdaptOptions) => AgentJob {
  let turns = new Map<string, CachedTurn>();
  let history: AgentHistoryTurn[] = [];
  const historyOf = (
    { historicalJobs, messagesByJob }: ThreadFacts,
    { trajectory = NO_TRAJECTORY, isLoading }: AdaptOptions,
  ) => {
    const next = new Map<string, CachedTurn>();
    for (const job of historicalJobs) {
      const messages = messagesByJob.get(job.id) ?? [];
      const attempts = attemptsOf(trajectory, job.id);
      const loading = isLoading?.(job) === true;
      const known = turns.get(job.id);
      const same =
        known?.job === job &&
        known.loading === loading &&
        known.attempts === attempts &&
        sameItems(known.messages, messages);
      next.set(
        job.id,
        same
          ? known
          : {
              job,
              messages,
              attempts,
              loading,
              turn: displayHistoryTurn(job, messages, attempts, loading),
            },
      );
    }
    turns = next;
    const shown = [...next.values()].map(({ turn }) => turn);
    if (!sameItems(history, shown)) history = shown;
    return history;
  };
  let events: AgentEvent[] = [];
  let held: { jobId: string; thread: AgentThreadApi; facts: ThreadFacts } | undefined;
  const factsOf = (job: AgentJobApi, thread: AgentThreadApi) => {
    if (held?.jobId !== job.id || held.thread !== thread) {
      held = { jobId: job.id, thread, facts: threadFacts(job, thread) };
    }
    return held.facts;
  };
  return (job, options = {}) => {
    const { thread, trajectory = NO_TRAJECTORY, isLoading } = options;
    const facts = thread ? factsOf(job, thread) : undefined;
    const attempts = attemptsOf(trajectory, job.id);
    const loading = isLoading?.(job) === true;
    const rows = turnRows(attempts, job);
    const shown = transcriptRows(rows, facts?.messagesByJob.get(job.id) ?? [], loading);
    // Most of what a turn records, such as a command's output while it runs, is in no row.
    if (!sameItems(events, shown)) events = shown;
    const source = thread?.forked_from;
    return {
      ...recordedJob(job),
      title: job.title ?? thread?.title ?? promptTitle(job.task_prompt),
      ...displayAttempts(job, attempts),
      events,
      ...liveFields(job, attempts, rows),
      ...workspaceGitProjection(options),
      ...(source ? { forkedFrom: { jobId: source.job_id, title: source.title } } : {}),
      ...projectThread(job, facts, attempts, loading),
      // A turn without its conversation is drawn alone, with whatever messages it has.
      ...(facts ? { historyTurns: historyOf(facts, options) } : {}),
    };
  };
}

export function toDisplayJob(job: AgentJobApi, options?: AdaptOptions): AgentJob {
  return createDisplayJobAdapter()(job, options);
}

function liveFields(
  job: AgentJobApi,
  attempts: readonly AttemptLog[],
  rows: AgentJob['events'],
): Pick<AgentJob, 'liveNote' | 'liveNoteStartedAt' | 'liveTool' | 'liveStage'> {
  if (job.state !== 'running') return {};
  const attempt = attempts.find(({ attempt_id: id }) => id === job.current_attempt_id);
  if (!attempt) return {};
  const { stage, note, startedAt, tool } = liveStatusOf(attempt, job, rows);
  return { liveStage: stage, liveNote: note, liveNoteStartedAt: startedAt, liveTool: tool };
}

function displayAttempts(
  job: AgentJobApi,
  attempts: readonly AttemptLog[],
): Pick<AgentJob, 'attempts' | 'currentAttemptNo'> {
  const shown = attempts.map((attempt, index): AgentAttempt => {
    const { attempt_id: id, attempt_no: no } = attempt;
    if (attempt.status !== 'superseded') {
      return { id, no, status: job.state === 'running' ? 'live' : 'finished' };
    }
    // One that was replaced does not prove a retry: a lost retained session can fail without one.
    const another = index < attempts.length - 1 ? ' Another run started.' : '';
    return { id, no, status: 'superseded', note: `This run was interrupted.${another}` };
  });
  return {
    attempts: shown,
    currentAttemptNo: shown.find(({ id }) => id === job.current_attempt_id)?.no,
  };
}
