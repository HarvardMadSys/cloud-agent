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
  getUsage: (jobId: string) => AgentJobUsageApi | null | undefined;
  setUsage: (jobId: string, usage: AgentJobUsageApi | null) => void;
  /**
   * Reads a conversation's turn and anchored page ahead of opening it; the open takes the answers
   * once, within `PREFETCH_FRESH_MS`.
   *
   * With `opening` the page is moving there now, so the reads serve it even once answered. A read
   * made earlier, on hover, does so only while `live`.
   */
  prefetch: (jobId: string, options?: { opening?: boolean }) => void;
  invalidate: (jobId?: string) => void;
}

export interface AgentReadScopeOptions {
  /**
   * Whether the owner's change stream is live: only then does a change reach `invalidate` before an
   * open could take an answered read.
   */
  live?: () => boolean;
}

export const PREFETCH_FRESH_MS = 10_000;

const ANCHORED = { anchor: true } satisfies ThreadHistoryOptions;

function threadKey(jobId: string, options?: ThreadHistoryOptions): string {
  return options ? JSON.stringify([jobId, options]) : jobId;
}

function belongsTo(key: string, jobId: string): boolean {
  return key === jobId || key.startsWith(`${JSON.stringify([jobId]).slice(0, -1)},`);
}

interface Prefetched<T> {
  at: number;
  read: Promise<T>;
  opening: boolean;
  settled: boolean;
  taken: boolean;
}

function usable<T>(entry: Prefetched<T> | undefined, live: () => boolean): entry is Prefetched<T> {
  return (
    entry !== undefined &&
    Date.now() - entry.at < PREFETCH_FRESH_MS &&
    (!entry.settled || entry.opening || live())
  );
}

/**
 * The first read that takes it drops it on a zero-delay timer: the sidebar and the page, which read
 * an opening conversation in the effects of one commit, share it.
 */
function takeRead<T>(
  held: Map<string, Prefetched<T>>,
  key: string,
  live: () => boolean,
): Promise<T> | undefined {
  const entry = held.get(key);
  if (!usable(entry, live)) {
    held.delete(key);
    return undefined;
  }
  if (!entry.taken) {
    entry.taken = true;
    setTimeout(() => {
      if (held.get(key) === entry) held.delete(key);
    }, 0);
  }
  return entry.read;
}

/** A failed read is forgotten, so the open asks again. */
function readAhead<T>(
  held: Map<string, Prefetched<T>>,
  key: string,
  read: () => Promise<T>,
  { live, opening }: { live: () => boolean; opening: boolean },
): void {
  const kept = held.get(key);
  if (usable(kept, live)) {
    kept.opening ||= opening;
    return;
  }
  const entry: Prefetched<T> = {
    at: Date.now(),
    read: read(),
    opening,
    settled: false,
    taken: false,
  };
  held.set(key, entry);
  entry.read.then(
    () => {
      entry.settled = true;
    },
    () => {
      if (held.get(key) === entry) held.delete(key);
    },
  );
}

/** Shares concurrent readers only; a read after settlement goes to the API. */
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

export function createAgentReadScope({
  live = () => false,
}: AgentReadScopeOptions = {}): AgentReadScope {
  const jobs = new Map<string, Promise<AgentJobApi>>();
  const threads = new Map<string, Promise<AgentThreadApi | null>>();
  const prefetchedJobs = new Map<string, Prefetched<AgentJobApi>>();
  const prefetchedThreads = new Map<string, Prefetched<AgentThreadApi | null>>();
  const readJob = (jobId: string) =>
    takeRead(prefetchedJobs, jobId, live) ?? pendingRead(jobs, jobId, getAgentJob);
  const readThread = (jobId: string, options?: ThreadHistoryOptions) => {
    const key = threadKey(jobId, options);
    return (
      takeRead(prefetchedThreads, key, live) ??
      pendingRead(threads, key, () =>
        options ? getAgentJobThread(jobId, options) : getAgentJobThread(jobId),
      )
    );
  };
  // Dies with the owner's scope, so that a snapshot never reaches another account's session.
  const usage = new Map<string, AgentJobUsageApi | null>();
  return {
    getAgentJob: readJob,
    getAgentJobThread: readThread,
    getUsage: (jobId) => usage.get(jobId),
    setUsage: (jobId, snapshot) => {
      usage.set(jobId, snapshot);
    },
    prefetch: (jobId, { opening = false } = {}) => {
      const anchored = threadKey(jobId, ANCHORED);
      readAhead(prefetchedJobs, jobId, () => pendingRead(jobs, jobId, getAgentJob), {
        live,
        opening,
      });
      readAhead(
        prefetchedThreads,
        anchored,
        () => pendingRead(threads, anchored, () => getAgentJobThread(jobId, ANCHORED)),
        { live, opening },
      );
    },
    invalidate: (jobId) => {
      // Usage snapshots stay: their versions decide what a later open shows.
      for (const held of [jobs, threads, prefetchedJobs, prefetchedThreads]) {
        for (const key of held.keys()) {
          if (jobId === undefined || belongsTo(key, jobId)) held.delete(key);
        }
      }
    },
  };
}
