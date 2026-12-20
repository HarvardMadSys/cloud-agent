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

import { MODEL_CONNECTIONS_CHANGED } from './composer/modelConnectionEvents';
import { isSubscriptionId, modelSetupRequired } from './composer/providedModels';

// First-run guidance: who gets it, how far along they are, and where it may
// speak — decided once, for the whole app.
//
// Someone is new until they have started a conversation. Archived ones count —
// putting a task away does not make its owner a stranger — and deleted ones do
// not, since they are gone from that owner's history. Progress is not stored:
// each step is read from what the owner has actually done, the model
// connection, GitHub connection and repositories `/config` reports, then the
// first conversation. A model the deployment provides counts as the model
// connection, and so does the owner's own plan once their newest task ran on
// it. Only Skip is remembered, per account in this browser, and Settings can
// undo it.
//
// The sidebar's getting-started row, the new-task page's checklist, the
// Getting started settings page and the conversation page all read this one
// answer. Places each asking for themselves would cost a request each and,
// sooner or later, different answers: a tick on one and none on another.

export type FirstRunStepId = 'model' | 'connect' | 'repository' | 'task';

/** The sidebar's next step, and how many of the steps are behind the owner. */
export interface FirstRunStep {
  next: FirstRunStepId;
  done: number;
  total: number;
  /** The model step is one Enable away; absent otherwise. See `FirstRunItem`. */
  enable?: true;
}

/** One step between this owner and a first task, and whether it is behind them. */
export interface FirstRunItem {
  id: FirstRunStepId;
  done: boolean;
  /**
   * Only on a model step not yet done: a connection the owner has could run
   * once enabled, so the step asks for that rather than a new connection.
   */
  enable?: true;
}

/**
 * The steps between this owner and a first task, in order, each with whether
 * it is behind them. A step nobody can take here is left out; with nothing to
 * set up, there is no list, and the new-task page is the whole story.
 * `started`: the owner has a conversation, so the first task is behind them.
 */
export function firstRunSteps(config: AgentConfigApi, started = false): FirstRunItem[] {
  const steps: FirstRunItem[] = [];
  // Every task runs on a model connection, so this comes first. It is behind
  // an owner who has one of their own that can run, and equally behind one the
  // deployment provides a model to: there is nothing for them to add. Where the
  // deployment does not let owners add one, the new-task page says so, and
  // there is nothing to do here. An owner whose connection could run but is
  // disabled has one already, and is asked to enable it, as the composer asks.
  // An owner whose newest task ran on their own plan with an agent's vendor
  // (`/config` names that source as where the next one starts) has something
  // to run on too, though `model_connection_required` counts no plan.
  if (config.model_connections_enabled === true) {
    const done =
      !modelSetupRequired(config) || isSubscriptionId(config.default_model_connection_id);
    const enable = !done && config.disabled_model_connections > 0;
    steps.push(enable ? { id: 'model', done, enable: true } : { id: 'model', done });
  }
  // Nobody can connect while the deployment's App is down or absent. The
  // new-task page says which; a step that cannot be taken is left out.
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
  /**
   * What the getting-started row and the new-task checklist show; `null` when
   * they show nothing.
   */
  step: FirstRunStep | null;
  /**
   * Every step with whether it is behind the owner, newcomer or not, for a
   * checklist; `null` until both answers are in. Asked for by `useFirstRunSteps`.
   */
  steps: FirstRunItem[] | null;
  /** Put the getting-started row away for this account, in this browser. */
  skip: () => void;
  /** A newcomer who put the row away, so Settings offers it back. */
  hidden: boolean;
  /** Bring the getting-started row back. */
  show: () => void;
  /** A checklist in view shows the steps, so the sidebar row need not. */
  listed: boolean;
  /** Say a checklist is on the page. Returns its leaving. */
  list: () => () => void;
  /** Ask for `steps` whatever the owner's history or Skip. Returns the release. */
  watch: () => () => void;
  /**
   * A `/config` read elsewhere on the page, such as the new-task box's after
   * Create repository: the steps follow it without a page change.
   */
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
 * Every step with its tick, for whoever is reading it, newcomer or not:
 * the Getting started settings page. `null` until it is known.
 */
export function useFirstRunSteps(): FirstRunItem[] | null {
  const { steps, watch } = useFirstRun();
  useEffect(() => watch(), [watch]);
  return steps;
}

/**
 * Mark a checklist of the steps as on the page while `shown`, before it is
 * painted, so the sidebar row never shows the same step beside it.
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

/** The new-task box, so guidance elsewhere on the page can hand it the caret. */
export const NEW_TASK_PROMPT_ID = 'new-task-prompt';

const skippedKey = (userId: string) =>
  `agents.gettingStarted.skipped.${encodeURIComponent(userId)}`;

interface History {
  /** Conversations counted up to two: two is enough to know it is not one. */
  count: 0 | 1 | 2;
  onlyThreadId: string | null;
}

/**
 * Keyed by the account in the layout, so a different account starts over.
 *
 * The question is asked when the app loads and again on each page change, but
 * only until the owner has two conversations. Until then the answer can still
 * change what someone is told: the first task is created on one page and
 * explained on the next. After it, nothing depends on it, so it is not asked
 * again until the next load.
 */
export function FirstRunProvider({
  userId,
  pageHidden = false,
  children,
}: {
  userId?: string;
  /**
   * The page is out of sight, kept mounted under a phone's open task list, and
   * so is any checklist on it: the sidebar row shows the next step meanwhile.
   */
  pageHidden?: boolean;
  children: ReactNode;
}) {
  const pathname = usePathname() ?? '';
  // `undefined` until the first answer, `null` when none could be had. A
  // failed re-check keeps the answer already in hand.
  const [history, setHistory] = useState<History | null | undefined>(undefined);
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  // Unknown until storage has been read, so a skipped row never flashes back.
  const [skipped, setSkipped] = useState<boolean | null>(null);
  // Counts model connection changes, so saving one finishes its step at once.
  const [connectionsChanged, setConnectionsChanged] = useState(0);
  const [watched, watch] = useReaders();
  const [listed, list] = useReaders();
  const settled = history?.count === 2;
  const newcomer = history?.count === 0;
  // Whose steps are asked for: a newcomer's while the row is up, and anyone's
  // while a page asks to show them.
  const tracked = (newcomer && skipped === false) || watched;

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
    if (!userId) return;
    try {
      setSkipped(window.localStorage.getItem(skippedKey(userId)) === '1');
    } catch {
      setSkipped(false);
    }
  }, [userId]);

  // A connection saved in Settings, in this tab or another, can finish the
  // model step without a page change here.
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

  // Where the owner is with their model and GitHub, asked of newcomers, and of
  // anyone while Settings shows the steps: nobody else is shown one.
  useEffect(() => {
    if (!tracked) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const next = await getAgentConfig();
        if (!cancelled) setConfig(next);
      } catch {
        // No step without it; the new-task page says what went wrong.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [tracked, pathname, connectionsChanged]);

  // The new-task box reads `/config` itself, with no page change, on Create
  // repository, its picker's Refresh and a return to the tab. The steps take
  // that answer too, so the checklist under the box agrees with the picker.
  const configRead = useCallback(
    (next: AgentConfigApi) => {
      if (tracked) setConfig(next);
    },
    [tracked],
  );

  const skip = useCallback(() => {
    setSkipped(true);
    if (!userId) return;
    try {
      window.localStorage.setItem(skippedKey(userId), '1');
    } catch {
      // Put away for this visit only.
    }
  }, [userId]);

  const show = useCallback(() => {
    setSkipped(false);
    if (!userId) return;
    try {
      window.localStorage.removeItem(skippedKey(userId));
    } catch {
      // Back for this visit only.
    }
  }, [userId]);

  const steps = useMemo((): FirstRunItem[] | null => {
    if (!config || history === undefined) return null;
    // A failed answer is read as no conversation: the first task is not ticked.
    const started = (history?.count ?? 0) > 0;
    const items = firstRunSteps(config, started);
    // Nothing to set up here: the first task is the whole list.
    return items.length ? items : [{ id: 'task', done: started }];
  }, [config, history]);

  const step = useMemo((): FirstRunStep | null => {
    if (!newcomer || skipped !== false || !config) return null;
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
      hidden: newcomer && skipped === true,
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
