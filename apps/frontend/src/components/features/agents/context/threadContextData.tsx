'use client';

// One conversation's Context view data, read and polled once for the whole page, and only while
// something shows it or is about to. It is kept with its conversation, so one's context never
// shows under another's title.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { getAgentThreadContext, type ThreadContextApi } from '@/lib/api/agents';
import { failure, type Message } from '@/lib/i18n/translate';
import { isActiveConversationState, isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';
import { UNANSWERED_READ_MS } from '../unansweredRead';

const CONTEXT_REFRESH_MS = 5_000;
/**
 * How long a read made before the view opens stands for the one that opening it makes. Shorter
 * than the refresh, which counts from that read.
 */
const PREPARED_MS = 4_000;

interface Loaded {
  /** The conversation this data belongs to. */
  key: string;
  view: ThreadContextApi | null;
  missing: boolean;
  /** Why the last read failed, translated as it is shown. */
  error: Message | null;
}

interface Store extends Loaded {
  retry: () => void;
}

/** Apart from the data, so that what only acts on it is not drawn again with every read. */
interface Actions {
  /** Count one showing surface while it is mounted. */
  watch: () => () => void;
  /** Read ahead of an opening. */
  prepare: () => void;
  open: () => void;
}

const ThreadContextStore = createContext<Store | null>(null);
const ThreadContextActions = createContext<Actions | null>(null);

export function ThreadContextProvider({
  job,
  onOpen,
  children,
}: {
  job: Pick<AgentJob, 'id' | 'threadId' | 'state' | 'conversationState'>;
  /** How this page shows the context when asked (`/context`). */
  onOpen: () => void;
  children: ReactNode;
}) {
  const key = job.threadId;
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [watchers, setWatchers] = useState(0);
  /** The conversation a reader is about to open the context of. */
  const [prepared, setPrepared] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const jobId = useRef(job.id);
  jobId.current = job.id;
  const shown = useRef(false);
  shown.current = watchers > 0;
  const watching = watchers > 0 || prepared === key;
  const current = loaded?.key === key ? loaded : null;

  const load = useCallback(
    async (signal: AbortSignal) => {
      try {
        const next = await getAgentThreadContext(jobId.current, signal);
        if (signal.aborted) return;
        setLoaded({ key, view: next, missing: next === null, error: null });
      } catch (cause) {
        if (signal.aborted) return;
        if (!shown.current) {
          // No one is waiting for this answer, and the view reads for itself when it opens.
          setPrepared(null);
          return;
        }
        const message = failure(cause, 'context.loadError');
        setLoaded((previous) =>
          previous?.key === key
            ? { ...previous, error: message }
            : { key, view: null, missing: false, error: message },
        );
      }
    },
    // Not `t`, which would read the conversation again at a change of language.
    [key],
  );

  // The one read under way. A new reason to read replaces it; the refresh waits for it instead, or
  // an answer slower than the refresh would never land. One that may never answer it replaces too.
  const inFlight = useRef<{ controller: AbortController; at: number } | null>(null);
  const read = useCallback(async () => {
    inFlight.current?.controller.abort();
    const started = { controller: new AbortController(), at: Date.now() };
    inFlight.current = started;
    await load(started.controller.signal);
    if (inFlight.current === started) inFlight.current = null;
  }, [load]);

  useEffect(() => {
    if (!watching) return undefined;
    void read();
    return () => {
      inFlight.current?.controller.abort();
      inFlight.current = null;
    };
  }, [read, watching, attempt, job.state, job.conversationState]);

  // Hiding the page gives up the read under way, which is owed when the page returns.
  useEffect(() => {
    if (!watching) return undefined;
    let owed = false;
    const onVisibility = () => {
      if (document.visibilityState !== 'visible') {
        if (!inFlight.current) return;
        inFlight.current.controller.abort();
        inFlight.current = null;
        owed = true;
      } else if (owed) {
        owed = false;
        if (!inFlight.current) void read();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [watching, read]);

  useEffect(() => {
    if (prepared === null) return undefined;
    const timer = window.setTimeout(() => setPrepared(null), PREPARED_MS);
    return () => window.clearTimeout(timer);
  }, [prepared]);

  const active =
    isActiveJobState(job.state) ||
    isActiveConversationState(job.conversationState) ||
    Boolean(current?.view?.latest?.turn_active);
  useEffect(() => {
    if (!watching || !active) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      const since = inFlight.current?.at;
      if (since === undefined || Date.now() - since >= UNANSWERED_READ_MS) void read();
    }, CONTEXT_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [watching, active, read]);

  const watch = useCallback(() => {
    setWatchers((count) => count + 1);
    return () => {
      setWatchers((count) => count - 1);
      // The next opening reads again.
      setPrepared(null);
    };
  }, []);
  const prepare = useCallback(() => setPrepared(key), [key]);
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  const store = useMemo<Store>(
    () => ({
      ...(current ?? { key, view: null, missing: false, error: null }),
      retry,
    }),
    [key, current, retry],
  );
  const actions = useMemo<Actions>(
    () => ({ watch, prepare, open: onOpen }),
    [watch, prepare, onOpen],
  );
  return (
    <ThreadContextActions.Provider value={actions}>
      <ThreadContextStore.Provider value={store}>{children}</ThreadContextStore.Provider>
    </ThreadContextActions.Provider>
  );
}

/** How the page shows its conversation's context, when it can. */
export function useOpenThreadContext(): (() => void) | undefined {
  return useContext(ThreadContextActions)?.open;
}

/**
 * Starts the read for a reader who is about to open the view, which then shows it instead of
 * making its own. Without an opening it is dropped.
 */
export function usePrepareThreadContext(): (() => void) | undefined {
  return useContext(ThreadContextActions)?.prepare;
}

/** Counts one more surface showing the data while `shown`, whether or not its code is here yet. */
export function useWatchThreadContext(shown: boolean): void {
  const watch = useContext(ThreadContextActions)?.watch;
  useEffect(() => (shown ? watch?.() : undefined), [shown, watch]);
}

/** The shared data, counted as one more surface showing it. */
export function useThreadContextData(): Store {
  const store = useContext(ThreadContextStore);
  if (!store) throw new Error('useThreadContextData needs a ThreadContextProvider');
  useWatchThreadContext(true);
  return store;
}
