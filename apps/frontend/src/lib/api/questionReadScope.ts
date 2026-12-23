import { CancelledError, type QueryKey } from '@tanstack/react-query';

import { appQueryClient } from '@/lib/query/appQueryClient';

import { listThreadQuestions, type AgentQuestionsApi } from './questions';

export const QUESTION_READ_TTL_MS = 500;

interface QuestionPace {
  intervalMs: number;
  /**
   * The longest wait while hints flow, which bounds only what a lost hint costs; the pushes'
   * `backstopMs` if unset.
   */
  pushedIntervalMs?: number;
  /** For a consumer that acts for an owner who is not looking, such as a desktop notification. */
  whileHidden?: boolean;
}

/**
 * The owner's change stream: a hint reads its conversation at once, so a clock is then only the
 * backstop.
 */
export interface QuestionPushes {
  live: () => boolean;
  /** Calls `listener` whenever `live` may have changed. */
  subscribe: (listener: () => void) => () => void;
  backstopMs: number;
}

export interface QuestionReadScope {
  listThreadQuestions: (threadId: string, signal?: AbortSignal) => Promise<AgentQuestionsApi>;
  /**
   * Drop snapshots and fence pending reads. With `refresh`, read again now: the one conversation,
   * or every watched one.
   */
  invalidate: (threadId?: string, refresh?: boolean) => void;
  /**
   * Call `read` now and on each tick of the one clock for `threadId`, which ticks as often as its
   * most frequent due consumer needs; every due consumer joins one request.
   */
  watch: (threadId: string, pace: QuestionPace, read: (hinted?: boolean) => void) => () => void;
}

interface QuestionWatcher extends QuestionPace {
  read: (hinted?: boolean) => void;
}

interface QuestionClock {
  watchers: Set<QuestionWatcher>;
  intervalMs: number | null;
  timer: ReturnType<typeof setInterval> | null;
}

function cancelled(): DOMException {
  return new DOMException('The read was cancelled.', 'AbortError');
}

/** A caller leaving the page cancels its wait without cancelling another reader. */
function withAbort<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) return Promise.reject(cancelled());
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(cancelled());
    signal.addEventListener('abort', abort, { once: true });
    void promise.then(
      (value) => {
        signal.removeEventListener('abort', abort);
        resolve(value);
      },
      (cause) => {
        signal.removeEventListener('abort', abort);
        reject(cause);
      },
    );
  });
}

function tabHidden(): boolean {
  return document.visibilityState === 'hidden';
}

function isDue(watcher: QuestionWatcher): boolean {
  return watcher.whileHidden === true || !tabHidden();
}

/**
 * One reference-counted clock per conversation, paused while the tab is hidden and slowed while
 * hints flow.
 */
type QuestionClocks = Pick<QuestionReadScope, 'watch'> & {
  refresh: (threadId?: string) => void;
};

export function createQuestionClocks(pushes?: QuestionPushes): QuestionClocks {
  const clocks = new Map<string, QuestionClock>();
  let stopFollowingPushes: (() => void) | null = null;

  function tick(clock: QuestionClock, hinted = false): void {
    for (const watcher of [...clock.watchers]) {
      if (clock.watchers.has(watcher) && isDue(watcher)) watcher.read(hinted);
    }
  }

  function paceOf(watcher: QuestionWatcher): number {
    if (!pushes?.live()) return watcher.intervalMs;
    return Math.max(watcher.intervalMs, watcher.pushedIntervalMs ?? pushes.backstopMs);
  }

  function schedule(clock: QuestionClock): void {
    let intervalMs: number | null = null;
    for (const watcher of clock.watchers) {
      if (isDue(watcher)) intervalMs = Math.min(intervalMs ?? Infinity, paceOf(watcher));
    }
    if (intervalMs === clock.intervalMs) return;
    if (clock.timer !== null) clearInterval(clock.timer);
    clock.intervalMs = intervalMs;
    clock.timer = intervalMs === null ? null : setInterval(() => tick(clock), intervalMs);
  }

  function scheduleAll(): void {
    for (const clock of [...clocks.values()]) schedule(clock);
  }

  function follow(following: boolean): void {
    if (following) {
      document.addEventListener('visibilitychange', onVisibilityChange);
      stopFollowingPushes = pushes?.subscribe(scheduleAll) ?? null;
      return;
    }
    document.removeEventListener('visibilitychange', onVisibilityChange);
    stopFollowingPushes?.();
    stopFollowingPushes = null;
  }

  function onVisibilityChange(): void {
    for (const clock of [...clocks.values()]) {
      schedule(clock);
      if (tabHidden()) continue;
      for (const watcher of [...clock.watchers]) {
        if (clock.watchers.has(watcher) && !watcher.whileHidden) watcher.read();
      }
    }
  }

  return {
    refresh: (threadId) => {
      const refreshed = threadId === undefined ? [...clocks.values()] : [clocks.get(threadId)];
      for (const clock of refreshed) if (clock) tick(clock, true);
    },
    watch: (threadId, { intervalMs, pushedIntervalMs, whileHidden }, read) => {
      const watcher: QuestionWatcher = { intervalMs, pushedIntervalMs, whileHidden, read };
      let clock = clocks.get(threadId);
      if (!clock) {
        clock = { watchers: new Set(), intervalMs: null, timer: null };
        if (clocks.size === 0) follow(true);
        clocks.set(threadId, clock);
      }
      const held = clock;
      held.watchers.add(watcher);
      schedule(held);
      if (isDue(watcher)) read();
      return () => {
        if (!held.watchers.delete(watcher)) return;
        schedule(held);
        if (held.watchers.size > 0) return;
        clocks.delete(threadId);
        if (clocks.size === 0) follow(false);
      };
    },
  };
}

const NAME = 'thread-questions';

let scopes = 0;

/**
 * The answers are in the app's query cache, under this owner's scope: readers that come within
 * `QUESTION_READ_TTL_MS` of an answer share it, and readers that come while a read is under way
 * join it. A failed read is not kept.
 */
export function createQuestionReadScope(pushes?: QuestionPushes): QuestionReadScope {
  const scope = (scopes += 1);
  const keyOf = (threadId?: string): QueryKey =>
    threadId === undefined ? [NAME, scope] : [NAME, scope, threadId];
  const clocks = createQuestionClocks(pushes);
  return {
    listThreadQuestions: (threadId, signal) => {
      if (signal?.aborted) return Promise.reject(cancelled());
      const read = appQueryClient
        .query({
          queryKey: keyOf(threadId),
          queryFn: ({ signal: request }) => listThreadQuestions(threadId, request),
          staleTime: QUESTION_READ_TTL_MS,
          gcTime: QUESTION_READ_TTL_MS,
          // Offline, a read fails at once and is not left waiting.
          networkMode: 'always',
        })
        .catch((cause: unknown) => {
          // Invalidated: an answer that the API adapter delivers after it is not shown.
          throw cause instanceof CancelledError ? cancelled() : cause;
        });
      return withAbort(read, signal);
    },
    invalidate: (threadId, refresh = false) => {
      // Removing a query cancels its read, and its readers get an AbortError.
      appQueryClient.removeQueries({ queryKey: keyOf(threadId) });
      if (refresh) clocks.refresh(threadId);
    },
    watch: clocks.watch,
  };
}
