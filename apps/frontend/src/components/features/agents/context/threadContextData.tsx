'use client';

// One conversation's Context view data, read and polled once for the whole page, and only while
// something shows it. It is kept with its conversation, so one's context never shows under
// another's title.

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

const CONTEXT_REFRESH_MS = 5_000;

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
  /** Count one showing surface while it is mounted. */
  watch: () => () => void;
  open: () => void;
}

const ThreadContextStore = createContext<Store | null>(null);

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
  const [attempt, setAttempt] = useState(0);
  const jobId = useRef(job.id);
  jobId.current = job.id;
  const watching = watchers > 0;
  const current = loaded?.key === key ? loaded : null;

  const load = useCallback(
    async (signal: AbortSignal) => {
      try {
        const next = await getAgentThreadContext(jobId.current, signal);
        if (signal.aborted) return;
        setLoaded({ key, view: next, missing: next === null, error: null });
      } catch (cause) {
        if (signal.aborted) return;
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

  useEffect(() => {
    if (!watching) return undefined;
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load, watching, attempt, job.state, job.conversationState]);

  const active =
    isActiveJobState(job.state) ||
    isActiveConversationState(job.conversationState) ||
    Boolean(current?.view?.latest?.turn_active);
  useEffect(() => {
    if (!watching || !active) return undefined;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load(controller.signal);
    }, CONTEXT_REFRESH_MS);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, [watching, active, load]);

  const watch = useCallback(() => {
    setWatchers((count) => count + 1);
    return () => setWatchers((count) => count - 1);
  }, []);
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  const store = useMemo<Store>(
    () => ({
      ...(current ?? { key, view: null, missing: false, error: null }),
      retry,
      watch,
      open: onOpen,
    }),
    [key, current, retry, watch, onOpen],
  );
  return <ThreadContextStore.Provider value={store}>{children}</ThreadContextStore.Provider>;
}

/** How the page shows its conversation's context, when it can. */
export function useOpenThreadContext(): (() => void) | undefined {
  return useContext(ThreadContextStore)?.open;
}

/** The shared data, counted as one more surface showing it. */
export function useThreadContextData(): Store {
  const store = useContext(ThreadContextStore);
  if (!store) throw new Error('useThreadContextData needs a ThreadContextProvider');
  const { watch } = store;
  useEffect(() => watch(), [watch]);
  return store;
}
