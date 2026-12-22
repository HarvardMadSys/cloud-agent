'use client';

import { usePathname } from 'next/navigation';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

import { getAgentConfig, listAgentConversations, type AgentConfigApi } from '@/lib/api/agents';

import { accountFlag } from './accountFlag';
import { MODEL_CONNECTIONS_CHANGED } from './composer/modelConnectionEvents';
import { isSubscriptionId } from './composer/providedModels';

// First-run guidance: who gets it, how far along they are, and where it may speak, decided once for
// the whole app. Someone is new until they have started a conversation, archived ones included.
// Progress is read from what the owner has done, never stored; only Skip is remembered, per account
// in this browser.

export type FirstRunStepId = 'model' | 'connect' | 'repository' | 'task';

export interface FirstRunStep {
  next: FirstRunStepId;
  done: number;
  total: number;
  /** The model step is one Enable away. */
  enable?: true;
}

interface FirstRunItem {
  id: FirstRunStepId;
  done: boolean;
  /** Only on a model step not yet done: a connection the owner has could run once enabled. */
  enable?: true;
}

/**
 * The steps between this owner and a first task, in order. A step nobody can take here is left
 * out. `started`: the owner has a conversation.
 */
export function firstRunSteps(config: AgentConfigApi, started = false): FirstRunItem[] {
  const steps: FirstRunItem[] = [];
  // Behind an owner with a connection of their own that can run or a model the deployment provides,
  // and behind one whose newest task ran on their own plan, which `model_connection_required` does
  // not count.
  if (config.model_connections_enabled === true) {
    const done =
      !config.model_connection_required || isSubscriptionId(config.default_model_connection_id);
    const enable = !done && config.disabled_model_connections > 0;
    steps.push(enable ? { id: 'model', done, enable: true } : { id: 'model', done });
  }
  // Nobody can connect while the deployment's App is down or absent.
  const github =
    config.github_load_status !== 'unavailable' &&
    (config.github_connected || Boolean(config.github_install_url));
  if (github) {
    steps.push({ id: 'connect', done: config.github_connected });
    steps.push({ id: 'repository', done: config.github_connected && config.repos.length > 0 });
  }
  if (steps.length === 0) return steps;
  steps.push({ id: 'task', done: started });
  return steps;
}

interface FirstRun {
  /** No conversation yet. False until the answer is in, so nothing flashes. */
  newcomer: boolean;
  /** The owner's only conversation, while there is exactly one. */
  onlyThreadId: string | null;
  /** What the getting-started row and the new-task checklist show. */
  step: FirstRunStep | null;
  /**
   * Every step, newcomer or not, for a checklist; `null` until both answers are in. Asked for by
   * `useFirstRunSteps`.
   */
  steps: FirstRunItem[] | null;
  skip: () => void;
  /** A newcomer who put the row away, so Settings offers it back. */
  hidden: boolean;
  show: () => void;
  /** A checklist in view shows the steps, so the sidebar row need not. */
  listed: boolean;
  /** Say a checklist is on the page. Returns its leaving. */
  list: () => () => void;
  /** Ask for `steps` whatever the owner's history or Skip. Returns the release. */
  watch: () => () => void;
  /** Takes a `/config` read elsewhere on the page. */
  configRead: (config: AgentConfigApi) => void;
}

const NOTHING_KNOWN: FirstRun = {
  newcomer: false,
  onlyThreadId: null,
  step: null,
  steps: null,
  skip: () => {},
  hidden: false,
  show: () => {},
  listed: false,
  list: () => () => {},
  watch: () => () => {},
  configRead: () => {},
};

const FirstRunContext = createContext<FirstRun>(NOTHING_KNOWN);

export function useFirstRun(): FirstRun {
  return useContext(FirstRunContext);
}

/**
 * Whether a page speaks to a newcomer. True only once the checklist's steps are known too, so that
 * what a first visit adds to the page arrives at once.
 */
export function isFirstVisit({ newcomer, steps }: FirstRun): boolean {
  return newcomer && steps !== null;
}

/** Every step with its tick, newcomer or not; `null` until it is known. */
export function useFirstRunSteps(): FirstRunItem[] | null {
  const { steps, watch } = useFirstRun();
  useEffect(() => watch(), [watch]);
  return steps;
}

/**
 * Mark a checklist as on the page while `shown`, before it is painted, so the sidebar row never
 * shows the same step beside it.
 */
export function useChecklistOnPage(shown: boolean): void {
  const { list } = useFirstRun();
  useLayoutEffect(() => (shown ? list() : undefined), [shown, list]);
}

/** A counter that a reader raises while it is on the page. */
function useReaders(): [boolean, () => () => void] {
  const [readers, setReaders] = useState(0);
  const enter = useCallback(() => {
    setReaders((count) => count + 1);
    return () => setReaders((count) => count - 1);
  }, []);
  return [readers > 0, enter];
}

/** The new-task box's id, so guidance elsewhere on the page can hand it the caret. */
export const NEW_TASK_PROMPT_ID = 'new-task-prompt';

const { useFlag: useSkipped } = accountFlag('agents.gettingStarted.skipped.', false);

interface History {
  /** Conversations counted up to two. */
  count: 0 | 1 | 2;
  onlyThreadId: string | null;
}

/**
 * Keyed by the account in the layout. The history is asked for on each page change only until the
 * owner has two conversations; after that nothing depends on it.
 */
export function FirstRunProvider({
  userId,
  pageHidden = false,
  children,
}: {
  userId?: string;
  /**
   * The page is kept mounted out of sight under a phone's open task list, and so is any checklist
   * on it.
   */
  pageHidden?: boolean;
  children: ReactNode;
}) {
  const pathname = usePathname() ?? '';
  // `undefined` until the first answer, `null` when none could be had.
  const [history, setHistory] = useState<History | null | undefined>(undefined);
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  const [skipped, setSkipped] = useSkipped(userId);
  const [connectionsChanged, setConnectionsChanged] = useState(0);
  const [watched, watch] = useReaders();
  const [listed, list] = useReaders();
  const settled = history?.count === 2;
  const newcomer = history?.count === 0;
  const tracked = (newcomer && !skipped) || watched;

  useEffect(() => {
    if (!userId || settled) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const { conversations } = await listAgentConversations({ includeArchived: true, limit: 2 });
        if (cancelled) return;
        const only = conversations.length === 1 ? conversations[0].job : null;
        setHistory({
          count: Math.min(conversations.length, 2) as History['count'],
          onlyThreadId: only ? only.thread_id : null,
        });
      } catch {
        if (!cancelled) setHistory((current) => current ?? null);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [userId, pathname, settled]);

  useEffect(() => {
    if (!tracked) return undefined;
    const changed = () => setConnectionsChanged((count) => count + 1);
    const storage = (event: StorageEvent) => {
      if (event.key === MODEL_CONNECTIONS_CHANGED) changed();
    };
    window.addEventListener(MODEL_CONNECTIONS_CHANGED, changed);
    window.addEventListener('storage', storage);
    return () => {
      window.removeEventListener(MODEL_CONNECTIONS_CHANGED, changed);
      window.removeEventListener('storage', storage);
    };
  }, [tracked]);

  useEffect(() => {
    if (!tracked) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const next = await getAgentConfig();
        if (!cancelled) setConfig(next);
      } catch {}
    })();
    return () => {
      cancelled = true;
    };
  }, [tracked, pathname, connectionsChanged]);

  const configRead = useCallback(
    (next: AgentConfigApi) => {
      if (tracked) setConfig(next);
    },
    [tracked],
  );

  const skip = useCallback(() => setSkipped(true), [setSkipped]);
  const show = useCallback(() => setSkipped(false), [setSkipped]);

  const steps = useMemo((): FirstRunItem[] | null => {
    if (!config || history === undefined) return null;
    // A failed answer is read as no conversation: the first task is not ticked.
    const started = (history?.count ?? 0) > 0;
    const items = firstRunSteps(config, started);
    return items.length ? items : [{ id: 'task', done: started }];
  }, [config, history]);

  const step = useMemo((): FirstRunStep | null => {
    if (!newcomer || skipped || !config) return null;
    const steps = firstRunSteps(config);
    const next = steps.find((item) => !item.done);
    if (!next) return null;
    return {
      next: next.id,
      done: steps.filter((item) => item.done).length,
      total: steps.length,
      ...(next.enable && { enable: true as const }),
    };
  }, [newcomer, skipped, config]);

  const value = useMemo(
    (): FirstRun => ({
      newcomer,
      onlyThreadId: history?.count === 1 ? history.onlyThreadId : null,
      step,
      steps,
      skip,
      hidden: newcomer && skipped,
      show,
      listed: listed && !pageHidden,
      list,
      watch,
      configRead,
    }),
    [
      newcomer,
      history,
      step,
      steps,
      skip,
      skipped,
      show,
      listed,
      pageHidden,
      list,
      watch,
      configRead,
    ],
  );

  return <FirstRunContext.Provider value={value}>{children}</FirstRunContext.Provider>;
}
