import { CancelledError, type QueryKey } from '@tanstack/react-query';

import { appQueryClient } from '@/lib/query/appQueryClient';

import type { ThreadHistoryOptions } from './agents/threads';
import { readThrough } from './agents/trajectoryPlaces';
import {
  getAgentJob,
  getAgentJobThread,
  readTrajectoryPage,
  type AgentJobApi,
  type AgentThreadApi,
  type TrajectoryPage,
} from './agents';
import { createShownTasks, type ShownTasks } from './shownTasks';

export interface AgentReadScope {
  getAgentJob: (jobId: string) => Promise<AgentJobApi>;
  getAgentJobThread: (
    jobId: string,
    options?: ThreadHistoryOptions,
  ) => Promise<AgentThreadApi | null>;
  /** The tasks shown last, for going back to one. */
  shownTasks: ShownTasks;
  /**
   * The newest page of what was done in a conversation, in attempts after `after`: the one that
   * `prefetch` read, once, or one asked for now.
   */
  readTrajectoryPage: (
    jobId: string,
    options?: { after?: number; signal?: AbortSignal },
  ) => Promise<TrajectoryPage>;
  /**
   * Reads a conversation's turn and anchored page ahead of opening it, and then the newest page of
   * its trajectory; the open takes the answers once, within `PREFETCH_FRESH_MS`. Of a task in
   * `shownTasks`, only what was added since is read.
   *
   * With `opening` the page is moving there now, so the reads serve it even once answered. A read
   * made earlier, on hover, does so only while `live`. Without `steps`, once `signal` is aborted,
   * or once another conversation is read ahead, the trajectory is not read.
   */
  prefetch: (
    jobId: string,
    options?: { opening?: boolean; steps?: boolean; signal?: AbortSignal },
  ) => void;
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

const pageKey = (jobId: string, after: number) => JSON.stringify([jobId, after]);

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

/** A failed read is forgotten, so the open asks again. Returns the read that serves the open. */
function readAhead<T>(
  held: Map<string, Prefetched<T>>,
  key: string,
  read: () => Promise<T>,
  { live, opening }: { live: () => boolean; opening: boolean },
): Prefetched<T> {
  const kept = held.get(key);
  if (usable(kept, live)) {
    kept.opening ||= opening;
    return kept;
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
  return entry;
}

const NAME = 'agent-reads';

let scopes = 0;

/**
 * Shares concurrent readers only, in the app's query cache: a read after settlement goes to the
 * API. A read whose session ended, which emptied the cache, never answers: nothing of it is shown.
 */
async function pendingRead<T>(queryKey: QueryKey, load: () => Promise<T>): Promise<T> {
  try {
    return await appQueryClient.query({
      queryKey,
      queryFn: load,
      staleTime: 0,
      gcTime: 0,
      // Offline, a read fails at once and is not left waiting.
      networkMode: 'always',
    });
  } catch (cause) {
    if (cause instanceof CancelledError) return new Promise<never>(() => undefined);
    throw cause;
  }
}

export function createAgentReadScope({
  live = () => false,
}: AgentReadScopeOptions = {}): AgentReadScope {
  const scope = (scopes += 1);
  /**
   * Counts invalidations, of all jobs and of each one: a read after one is sent anew, under another
   * key, while a read under way ends as it would for the readers it has.
   */
  let epoch = 0;
  const changes = new Map<string, number>();
  const keyOf = (jobId: string, ...read: unknown[]): QueryKey => [
    NAME,
    scope,
    epoch,
    jobId,
    changes.get(jobId) ?? 0,
    ...read,
  ];
  const loadJob = (jobId: string) => pendingRead(keyOf(jobId, 'job'), () => getAgentJob(jobId));
  const loadThread = (jobId: string, options?: ThreadHistoryOptions) =>
    pendingRead(keyOf(jobId, 'thread', options ?? null), () =>
      options ? getAgentJobThread(jobId, options) : getAgentJobThread(jobId),
    );
  const prefetchedJobs = new Map<string, Prefetched<AgentJobApi>>();
  const prefetchedThreads = new Map<string, Prefetched<AgentThreadApi | null>>();
  const readJob = (jobId: string) => takeRead(prefetchedJobs, jobId, live) ?? loadJob(jobId);
  const readThread = (jobId: string, options?: ThreadHistoryOptions) =>
    takeRead(prefetchedThreads, threadKey(jobId, options), live) ?? loadThread(jobId, options);
  const prefetchedPages = new Map<string, Prefetched<TrajectoryPage>>();
  /** The conversation read ahead last. */
  let wanted: string | null = null;
  // It dies with the owner's scope, so that it never reaches another account's session.
  const shownTasks = createShownTasks();
  return {
    getAgentJob: readJob,
    getAgentJobThread: readThread,
    shownTasks,
    readTrajectoryPage: (jobId, { after = 0, signal } = {}) =>
      takeRead(prefetchedPages, pageKey(jobId, after), live) ??
      readTrajectoryPage(jobId, { after, signal }),
    prefetch: (jobId, { opening = false, steps = true, signal } = {}) => {
      wanted = jobId;
      const shown = shownTasks.get(jobId);
      // Left at another turn, the page first reads the one it opens on (`threadHistory.ts`).
      const since = shown?.job.id === jobId ? shown.thread.sync_cursor : undefined;
      const page = since ? { after: since } : ANCHORED;
      const key = threadKey(jobId, page);
      const turn = readAhead(prefetchedJobs, jobId, () => loadJob(jobId), { live, opening });
      readAhead(prefetchedThreads, key, () => loadThread(jobId, page), { live, opening });
      if (!steps) return;
      const after = shown ? readThrough(shown.trajectory) : 0;
      const readPage = () => {
        readAhead(
          prefetchedPages,
          pageKey(jobId, after),
          () => readTrajectoryPage(jobId, { after }),
          {
            live,
            opening,
          },
        );
      };
      if (opening) {
        readPage();
        return;
      }
      // It can be large: a row that is only passed over does not ask for it.
      const isWanted = () =>
        wanted === jobId &&
        prefetchedJobs.get(jobId) === turn &&
        (turn.opening || (live() && !signal?.aborted));
      turn.read.then(
        () => {
          if (isWanted()) readPage();
        },
        () => undefined,
      );
    },
    invalidate: (jobId) => {
      // Not `shownTasks`: a page that shows one reads the task again behind it.
      if (jobId === undefined) {
        epoch += 1;
        changes.clear();
      } else {
        changes.set(jobId, (changes.get(jobId) ?? 0) + 1);
      }
      for (const held of [prefetchedJobs, prefetchedThreads, prefetchedPages]) {
        for (const key of held.keys()) {
          if (jobId === undefined || belongsTo(key, jobId)) held.delete(key);
        }
      }
    },
  };
}
