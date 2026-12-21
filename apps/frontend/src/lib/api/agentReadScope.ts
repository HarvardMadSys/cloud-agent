import type { ThreadHistoryOptions } from './agents/threads';
import {
  getAgentJob,
  getAgentJobThread,
  type AgentJobApi,
  type AgentJobUsageApi,
  type AgentThreadApi,
} from './agents';

export interface AgentReadScope {
  getAgentJob: (jobId: string) => Promise<AgentJobApi>;
  getAgentJobThread: (
    jobId: string,
    options?: ThreadHistoryOptions,
  ) => Promise<AgentThreadApi | null>;
  /** The usage snapshot kept for a turn, or undefined when none was kept. */
  getUsage: (jobId: string) => AgentJobUsageApi | null | undefined;
  /** Keep a turn's usage snapshot within this owner's scope. */
  setUsage: (jobId: string, usage: AgentJobUsageApi | null) => void;
  /**
   * Read a conversation's turn and its anchored page ahead of opening it. The
   * answers serve the open that follows, for `PREFETCH_FRESH_MS`, and a read
   * still fresh is not asked again.
   */
  prefetch: (jobId: string) => void;
  /** Drop pending and prefetched reads before a mutation, forced reload, or stream resync. */
  invalidate: (jobId?: string) => void;
}

/**
 * How long a read made ahead of opening a conversation answers that opening.
 * It covers pointing at a sidebar row, clicking it, and the route's own
 * request before the page asks; a change the owner's change stream reports
 * drops it sooner (`invalidate`).
 */
export const PREFETCH_FRESH_MS = 10_000;

/** The thread page a conversation opens on, as `readConversationSelection` asks for it. */
const ANCHORED = { anchor: true } satisfies ThreadHistoryOptions;

function threadKey(jobId: string, options?: ThreadHistoryOptions): string {
  return options ? JSON.stringify([jobId, options]) : jobId;
}

/** Whether `key`, of the job reads or the thread pages, belongs to `jobId`. */
function belongsTo(key: string, jobId: string): boolean {
  return key === jobId || key.startsWith(`${JSON.stringify([jobId]).slice(0, -1)},`);
}

interface Prefetched<T> {
  at: number;
  read: Promise<T>;
}

/** A prefetched read still fresh enough to answer, forgetting one that is not. */
function freshRead<T>(held: Map<string, Prefetched<T>>, key: string): Promise<T> | undefined {
  const entry = held.get(key);
  if (entry && Date.now() - entry.at < PREFETCH_FRESH_MS) return entry.read;
  held.delete(key);
  return undefined;
}

/** Keep a prefetched read; a failed one is forgotten, so the open asks again. */
function keepRead<T>(held: Map<string, Prefetched<T>>, key: string, read: Promise<T>): void {
  const entry = { at: Date.now(), read };
  held.set(key, entry);
  read.catch(() => {
    if (held.get(key) === entry) held.delete(key);
  });
}

/** Share concurrent readers only; every read after settlement goes to the API. */
function pendingRead<T>(
  pending: Map<string, Promise<T>>,
  jobId: string,
  load: (jobId: string) => Promise<T>,
): Promise<T> {
  const held = pending.get(jobId);
  if (held) return held;
  const request = load(jobId);
  pending.set(jobId, request);
  const clear = () => {
    // An invalidation may already have installed a newer request for this id.
    if (pending.get(jobId) === request) pending.delete(jobId);
  };
  void request.then(clear, clear);
  return request;
}

/**
 * Each signed-in provider creates its own scope; nothing is held globally.
 * Only a prefetched read outlives its settlement, and only for its opening.
 */
export function createAgentReadScope(): AgentReadScope {
  const jobs = new Map<string, Promise<AgentJobApi>>();
  const threads = new Map<string, Promise<AgentThreadApi | null>>();
  const prefetchedJobs = new Map<string, Prefetched<AgentJobApi>>();
  const prefetchedThreads = new Map<string, Prefetched<AgentThreadApi | null>>();
  const readJob = (jobId: string) =>
    freshRead(prefetchedJobs, jobId) ?? pendingRead(jobs, jobId, getAgentJob);
  const readThread = (jobId: string, options?: ThreadHistoryOptions) => {
    const key = threadKey(jobId, options);
    return (
      freshRead(prefetchedThreads, key) ??
      pendingRead(threads, key, () =>
        options ? getAgentJobThread(jobId, options) : getAgentJobThread(jobId),
      )
    );
  };
  // Kept usage snapshots, one per turn. They die with the owner's scope, so a
  // sign-out or account switch cannot carry a snapshot into the next session.
  const usage = new Map<string, AgentJobUsageApi | null>();
  return {
    getAgentJob: readJob,
    getAgentJobThread: readThread,
    getUsage: (jobId) => usage.get(jobId),
    setUsage: (jobId, snapshot) => {
      usage.set(jobId, snapshot);
    },
    prefetch: (jobId) => {
      const anchored = threadKey(jobId, ANCHORED);
      if (!freshRead(prefetchedJobs, jobId)) keepRead(prefetchedJobs, jobId, readJob(jobId));
      if (!freshRead(prefetchedThreads, anchored))
        keepRead(prefetchedThreads, anchored, readThread(jobId, ANCHORED));
    },
    invalidate: (jobId) => {
      // Kept usage snapshots are deliberately not dropped here: their versions
      // already decide what a later open shows, and this clears the pending
      // and prefetched reads only.
      for (const held of [jobs, threads, prefetchedJobs, prefetchedThreads]) {
        for (const key of held.keys()) {
          if (jobId === undefined || belongsTo(key, jobId)) held.delete(key);
        }
      }
    },
  };
}
