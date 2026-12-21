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
   * answers serve the open that follows, once, within `PREFETCH_FRESH_MS`, and
   * a read that can still serve it is not asked again.
   *
   * `opening`: the page is moving to the conversation now, after a click or a
   * created task, so these reads are the open's own and serve it even once
   * they have answered. A read made earlier, while a mouse rested on a row,
   * serves it once answered only while the owner's change stream is live
   * (`AgentReadScopeOptions.live`).
   */
  prefetch: (jobId: string, options?: { opening?: boolean }) => void;
  /** Drop pending and prefetched reads before a mutation, forced reload, or stream resync. */
  invalidate: (jobId?: string) => void;
}

export interface AgentReadScopeOptions {
  /**
   * Whether the owner's change stream is live in this tab. Only then does a
   * change reach `invalidate` before an open could take a read made ahead of
   * it, so only then does an answered read made before the open serve it.
   * Without it, the default, such a read serves the open only while pending.
   */
  live?: () => boolean;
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
  /** Made or joined as the page moved to the conversation. */
  opening: boolean;
  /** The read has answered. */
  settled: boolean;
  /** An open has taken it. */
  taken: boolean;
}

/** Whether a prefetched read may still answer an open. */
function usable<T>(entry: Prefetched<T> | undefined, live: () => boolean): entry is Prefetched<T> {
  return (
    entry !== undefined &&
    Date.now() - entry.at < PREFETCH_FRESH_MS &&
    (!entry.settled || entry.opening || live())
  );
}

/**
 * The prefetched read an open takes, if one may answer it. The first read that
 * takes it drops it on a zero-delay timer, so the sidebar and the page, which
 * read an opening conversation in the effects of one commit, share it, and a
 * later read, such as coming back to the conversation, goes to the API.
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

/**
 * Keep `read` for the open that follows, unless a read kept already can serve
 * it. A failed read is forgotten, so the open asks again.
 */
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
