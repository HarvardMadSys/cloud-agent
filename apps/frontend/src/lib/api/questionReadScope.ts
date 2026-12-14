import { listThreadQuestions, type AgentQuestionsApi } from './questions';

export const QUESTION_READ_TTL_MS = 500;

/** How often one consumer needs a conversation's questions read. */
export interface QuestionPace {
  /** The longest this consumer may wait between two reads while nothing pushes question hints. */
  intervalMs: number;
  /**
   * The longest it may wait while hints flow; the pushes' backstop if unset.
   * A hint reads at once, so this only bounds what a lost hint costs.
   */
  pushedIntervalMs?: number;
  /**
   * Keep reading while the tab is hidden. Only a consumer that acts for an
   * owner who is not looking, such as a desktop notification, needs to; one
   * that only draws on the page waits until the tab is shown again.
   */
  whileHidden?: boolean;
}

/**
 * The owner's change stream, as the question clocks need it. While it flows,
 * a question hint reads its conversation at once (`invalidate(threadId, true)`),
 * so a clock is only the backstop for a hint that was lost.
 */
export interface QuestionPushes {
  /** Whether hints are flowing in this tab now. */
  live: () => boolean;
  /** Call `listener` whenever `live` may have changed. Returns the function that stops. */
  subscribe: (listener: () => void) => () => void;
  /** How long a consumer without its own `pushedIntervalMs` waits while hints flow. */
  backstopMs: number;
}

export interface QuestionReadScope {
  listThreadQuestions: (threadId: string, signal?: AbortSignal) => Promise<AgentQuestionsApi>;
  /**
   * Drop cached snapshots and fence pending reads after a turn change or answer.
   * With `refresh`, read again now: the one conversation, or without
   * `threadId` every watched one, as after a gap in pushes.
   */
  invalidate: (threadId?: string, refresh?: boolean) => void;
  /**
   * Call `read` on this tab's one clock for `threadId`: now, then on every
   * tick, while the consumer is due. The clock ticks as often as its most
   * frequent due consumer needs at the time (`pushedIntervalMs` while hints
   * flow), and every due consumer reads on each tick, so they join one
   * request. Returns the function that leaves the clock.
   */
  watch: (threadId: string, pace: QuestionPace, read: (hinted?: boolean) => void) => () => void;
}

interface QuestionRead {
  promise: Promise<AgentQuestionsApi>;
  controller: AbortController;
  settledAt: number | null;
}

interface QuestionWatcher extends QuestionPace {
  read: (hinted?: boolean) => void;
}

interface QuestionClock {
  watchers: Set<QuestionWatcher>;
  intervalMs: number | null;
  timer: ReturnType<typeof setInterval> | null;
}

/** A caller leaving the page cancels its wait without cancelling another reader. */
function withAbort<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted)
    return Promise.reject(new DOMException('The read was cancelled.', 'AbortError'));
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(new DOMException('The read was cancelled.', 'AbortError'));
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
 * One reference-counted clock per conversation, and the one place that pauses
 * them while the tab is hidden and slows them while hints flow. A clock exists
 * while a consumer watches its conversation and stops with the last one.
 */
type QuestionClocks = Pick<QuestionReadScope, 'watch'> & {
  /** Read `threadId` again now, or every watched conversation without one. */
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

  /** How long `watcher` may wait between two reads now. */
  function paceOf(watcher: QuestionWatcher): number {
    if (!pushes?.live()) return watcher.intervalMs;
    return Math.max(watcher.intervalMs, watcher.pushedIntervalMs ?? pushes.backstopMs);
  }

  /** Tick as often as the most frequent due consumer needs now; not at all if none is due. */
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

  /** Follow what the clocks depend on while any clock exists, and nothing after. */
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
      // What the page shows paused while the tab was hidden: catch it up now.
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

/**
 * Each owner's shell shares pending reads, briefly shares settled poll
 * results, and reads each conversation on one clock however many consumers
 * show it. Given the owner's `pushes`, the clocks keep only the backstop
 * while question hints flow.
 */
export function createQuestionReadScope(pushes?: QuestionPushes): QuestionReadScope {
  const reads = new Map<string, QuestionRead>();
  const clocks = createQuestionClocks(pushes);
  return {
    listThreadQuestions: (threadId, signal) => {
      if (signal?.aborted) {
        return Promise.reject(new DOMException('The read was cancelled.', 'AbortError'));
      }
      const now = Date.now();
      for (const [id, held] of reads) {
        if (held.settledAt !== null && now - held.settledAt >= QUESTION_READ_TTL_MS)
          reads.delete(id);
      }
      let held = reads.get(threadId);
      if (!held) {
        const controller = new AbortController();
        // Fence the promise too: an API adapter that ignores cancellation
        // must not deliver an invalidated snapshot to any remaining reader.
        const promise = withAbort(
          listThreadQuestions(threadId, controller.signal),
          controller.signal,
        );
        held = { promise, controller, settledAt: null };
        reads.set(threadId, held);
        const entry = held;
        void promise.then(
          () => {
            if (reads.get(threadId) === entry) entry.settledAt = Date.now();
          },
          () => {
            if (reads.get(threadId) === entry) reads.delete(threadId);
          },
        );
      }
      return withAbort(held.promise, signal);
    },
    invalidate: (threadId, refresh = false) => {
      if (threadId === undefined) {
        for (const held of reads.values()) held.controller.abort();
        reads.clear();
      } else {
        reads.get(threadId)?.controller.abort();
        reads.delete(threadId);
      }
      if (refresh) clocks.refresh(threadId);
    },
    watch: clocks.watch,
  };
}
