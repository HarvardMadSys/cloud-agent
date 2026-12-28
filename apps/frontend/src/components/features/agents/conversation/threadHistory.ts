import type { AgentJobApi, AgentThreadApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { latestJob } from '../conversationJob';

type HistoryReads = Pick<AgentReadScope, 'getAgentJob' | 'getAgentJobThread'>;

/** Retain immutable older pages; never let a preview replace a fuller message. */
export function mergeThreadHistory(
  held: AgentThreadApi | null,
  page: AgentThreadApi,
  older = false,
): AgentThreadApi {
  if (held?.thread_id !== page.thread_id) return page;
  const jobs = new Map(held.jobs.map((job) => [job.id, job]));
  for (const job of page.jobs) {
    if ((jobs.get(job.id)?.revision ?? 0) <= job.revision) jobs.set(job.id, job);
  }
  const messages = new Map(held.messages.map((message) => [message.id, message]));
  for (const message of page.messages) {
    const previous = messages.get(message.id);
    if (!previous || previous.content.length <= message.content.length)
      messages.set(message.id, message);
  }
  const orderedJobs = [...jobs.values()].sort((left, right) => left.turn_no - right.turn_no);
  const turns = new Map(orderedJobs.map((job) => [job.id, job.turn_no]));
  const phase = (message: AgentThreadApi['messages'][number]) =>
    message.role === 'user' && !message.mid_turn ? 0 : 1;
  return {
    ...held,
    ...page,
    jobs: orderedJobs,
    messages: [...messages.values()].sort(
      (left, right) =>
        (turns.get(left.job_id) ?? 1) - (turns.get(right.job_id) ?? 1) ||
        phase(left) - phase(right) ||
        left.id - right.id,
    ),
    next_cursor: older ? page.next_cursor : held.next_cursor,
  };
}

/**
 * `thread` with the whole prompt of each turn in `prompts`, by job id, where its own copy is a
 * preview: a prompt the page showed in full stays so once its turn is history.
 */
export function withWholePrompts(
  thread: AgentThreadApi,
  prompts: ReadonlyMap<string, string>,
): AgentThreadApi {
  const messages = thread.messages.map((message) => {
    const prompt = message.role === 'user' && !message.mid_turn && prompts.get(message.job_id);
    return message.content_truncated && prompt && prompt.startsWith(message.content)
      ? { ...message, content: prompt, content_truncated: false, next_offset: null }
      : message;
  });
  return { ...thread, messages };
}

async function withCurrent(reads: HistoryReads, snapshot: AgentThreadApi | null) {
  const currentId = snapshot?.current_job_id;
  if (
    !snapshot ||
    !currentId ||
    snapshot.jobs.some((job) => job.id === currentId && !job.thread_preview)
  )
    return snapshot;
  const current = await reads.getAgentJob(currentId);
  return {
    ...snapshot,
    jobs: [...snapshot.jobs.filter((job) => job.id !== currentId), current].sort(
      (a, b) => a.turn_no - b.turn_no,
    ),
  };
}

export async function readConversationSelection(reads: AgentReadScope, jobId: string) {
  const [job, page] = await Promise.all([
    reads.getAgentJob(jobId),
    reads.getAgentJobThread(jobId, { anchor: true }),
  ]);
  const thread = await withCurrent(reads, page);
  return { job, thread, latest: latestJob([job, ...(thread?.jobs ?? [])]) ?? job };
}

function handedOff(snapshot: AgentThreadApi | null, jobId: string, handOff?: boolean): boolean {
  const current = snapshot?.current_job_id;
  return Boolean(handOff && current) && current !== jobId;
}

/**
 * Scoped to one mounted owner's hook; no transcript survives an account change. `start` is the
 * conversation the page already shows, whose next read asks only for what was added since.
 */
export function createThreadHistoryReader(
  reads: HistoryReads,
  start?: { jobId: string; thread: AgentThreadApi },
) {
  let held: AgentThreadApi | null = start?.thread ?? null;
  let selectedJob = start?.jobId ?? '';
  let selectedTurn = held?.jobs.find((job) => job.id === selectedJob)?.turn_no ?? 0;
  let version = 0;

  async function tail(jobId: string, snapshot: AgentThreadApi, cursor: string) {
    let next: string | null | undefined = cursor;
    const visited = new Set<string>();
    while (next) {
      if (visited.has(next)) throw new Error('Thread history cursor did not advance');
      visited.add(next);
      const page = await reads.getAgentJobThread(jobId, { after: next });
      if (!page) return null;
      snapshot = mergeThreadHistory(snapshot, page);
      next = page.next_cursor;
    }
    return snapshot;
  }

  return {
    /**
     * `handOff`: the caller shows the current turn instead of `jobId` when that is another turn.
     * Such a read is not held, so the current turn's read is not joined to it across the turns
     * between them.
     */
    async read(jobId: string, handOff?: boolean) {
      const request = ++version;
      const previous = held;
      let snapshot: AgentThreadApi | null;
      if (previous?.sync_cursor && selectedJob === jobId) {
        snapshot = await tail(jobId, previous, previous.sync_cursor);
      } else {
        const page = await reads.getAgentJobThread(jobId, { anchor: true });
        const anchorTurn = page?.jobs.find((job) => job.id === jobId)?.turn_no ?? 0;
        const oldestTurn = page?.jobs[0]?.turn_no ?? 0;
        // A jump to a distant historical URL starts a new window; keeping old rows must not hide
        // the gap between windows.
        const newWindow = anchorTurn < selectedTurn || oldestTurn > selectedTurn + 1;
        snapshot = page && mergeThreadHistory(previous, page, newWindow);
        if (
          !newWindow &&
          snapshot &&
          previous?.sync_cursor &&
          previous.thread_id === snapshot.thread_id
        ) {
          snapshot = await tail(jobId, snapshot, previous.sync_cursor);
        }
      }
      snapshot = await withCurrent(reads, snapshot);
      if (request === version && !handedOff(snapshot, jobId, handOff)) {
        held = snapshot;
        selectedJob = jobId;
        selectedTurn = snapshot?.jobs.find((job) => job.id === jobId)?.turn_no ?? 0;
      }
      return snapshot;
    },
    async older(jobId: string) {
      const request = version;
      if (!held?.next_cursor || selectedJob !== jobId) return null;
      const page = await reads.getAgentJobThread(jobId, { cursor: held.next_cursor });
      if (!page || request !== version || held?.thread_id !== page.thread_id) return null;
      held = mergeThreadHistory(held, page, true);
      return held;
    },
  };
}

export interface HeldThreadLog {
  threadId: string;
  reads: AgentReadScope;
  events: AgentThreadEventApi[];
  /** Where the next read of the conversation's events resumes (`resumeAfter`). */
  after: number;
  /** Whether it has every streamed piece of its answers (`listAgentThreadEvents`). */
  whole?: boolean;
}

/** The held log, if the read of `thread` can go on from it: `whole` needs every piece in it. */
export function usableLog(
  held: HeldThreadLog | null,
  thread: AgentThreadApi | null,
  reads: AgentReadScope,
  whole: boolean,
): HeldThreadLog | null {
  if (!held || held.reads !== reads || held.threadId !== thread?.thread_id) return null;
  return whole && !held.whole ? null : held;
}

/** Whether the log has every piece once `added` follows `held`, read with them or not (`whole`). */
export function staysWhole(
  held: HeldThreadLog | null,
  added: readonly AgentThreadEventApi[],
  whole: boolean,
): boolean {
  return whole || (added.length === 0 && Boolean(held?.whole));
}

/** How far a turn had got: 2 once it had ended, 1 once a host had claimed it, 0 otherwise. */
function progress(state: string): number {
  if (state === 'succeeded' || state === 'failed' || state === 'cancelled') return 2;
  return state === 'running' ? 1 : 0;
}

/**
 * Where the next read of a conversation's events resumes after `held`, given its turns as read
 * before the log's events. An id is drawn when an event is written but seen when it commits, so an
 * earlier id can still be committing when a later one is read. All of a turn's events are stored
 * before it ends, and a conversation runs one turn at a time, so only the newest turn the log
 * holds is read again, with the one before it when it had not been claimed yet.
 */
export function resumeAfter(
  held: readonly AgentThreadEventApi[],
  rows: readonly AgentJobApi[],
): number {
  let newest: AgentThreadEventApi | undefined;
  let last = 0;
  for (const event of held) {
    if (!newest || event.turn_no > newest.turn_no) newest = event;
    last = Math.max(last, event.id);
  }
  if (!newest) return 0;
  const jobId = newest.job_id;
  const reached = Math.max(
    0,
    ...rows.filter((row) => row.id === jobId).map((row) => progress(row.state)),
  );
  if (reached === 2) return last;
  const turns = [...new Set(held.map((event) => event.turn_no))].sort((a, b) => b - a);
  const from = reached === 1 ? turns[0] : (turns[1] ?? turns[0]);
  let first = Infinity;
  for (const event of held) {
    if (event.turn_no >= from && event.id < first) first = event.id;
  }
  return first - 1;
}
