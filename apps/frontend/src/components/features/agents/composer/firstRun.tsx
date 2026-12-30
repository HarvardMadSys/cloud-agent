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

import { accountFlag } from '@/lib/storedSetting';
import { onModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { isSubscriptionId } from '@/components/features/agents/models/providedModels';

// First-run guidance: who gets it, how far along they are, and where it may speak, decided once for
// the whole app. Someone is new until they have started a conversation, archived ones included. The
// guide goes on until their second one, so that who ran the first task without a repository still
// finds how to work on their own. Progress is read from what the owner has done, never stored; only
// Skip is remembered, per account in this browser.

export type FirstRunStepId = 'model' | 'task' | 'connect' | 'repository';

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
 * This owner's first steps, in order: the first task needs no repository, so GitHub comes after it.
 * A step nobody can take here is left out, and so is a model that the deployment provides, which
 * the owner never had to connect. `started`: the owner has a conversation.
 */
export function firstRunSteps(config: AgentConfigApi, started = false): FirstRunItem[] {
  const steps: FirstRunItem[] = [];
  if (config.model_connections_enabled === true) {
    // Behind an owner with a connection of their own that can run, and behind one whose newest task
    // ran on their own plan, which `model_connection_required` does not count.
    const onPlan = isSubscriptionId(config.default_model_connection_id);
    const provided = !config.model_connection_required && !config.model_connections.length;
    const done = !config.model_connection_required || onPlan;
    const enable = !done && config.disabled_model_connections > 0;
    if (enable) steps.push({ id: 'model', done, enable: true });
    else if (onPlan || !provided) steps.push({ id: 'model', done });
  }
  steps.push({ id: 'task', done: started });
  // Nobody can connect while the deployment's App is down or absent.
  const github =
    config.github_load_status !== 'unavailable' &&
    (config.github_connected || Boolean(config.github_install_url));
  if (github) {
    steps.push({ id: 'connect', done: config.github_connected });
    // Unknown while GitHub does not answer, and nothing the owner can do about it.
    const covered = config.repos.length > 0 || (config.repos_incomplete && !config.repos_withheld);
    steps.push({ id: 'repository', done: config.github_connected && covered });
  }
  return steps;
}

interface FirstRun {
  /** No conversation yet. False until the answer is in, so nothing flashes. */
  newcomer: boolean;
  /** Whether the owner is new is not known yet. */
  asking: boolean;
  /** The owner's only conversation, while there is exactly one. */
  onlyThreadId: string | null;
  /** The next step, for an owner with at most one conversation who has not put the guide away. */
  step: FirstRunStep | null;
  /**
   * Every step, newcomer or not; `null` until both answers are in. Asked for by `useFirstRunSteps`.
   */
  steps: FirstRunItem[] | null;
  skip: () => void;
  /** The guide was put away with steps still ahead, so Settings offers it back. */
  hidden: boolean;
  show: () => void;
  /** The page in view says the next step itself, so the sidebar row need not. */
  onPage: boolean;
  /** Say that the page does. Returns its leaving. */
  showOnPage: () => () => void;
  /** Ask for `steps` whatever the owner's history or Skip. Returns the release. */
  watch: () => () => void;
  /** Takes a `/config` read elsewhere on the page. */
  configRead: (config: AgentConfigApi) => void;
}

const NOTHING_KNOWN: FirstRun = {
  newcomer: false,
  asking: false,
  onlyThreadId: null,
  step: null,
  steps: null,
  skip: () => {},
  hidden: false,
  show: () => {},
  onPage: false,
  showOnPage: () => () => {},
  watch: () => () => {},
  configRead: () => {},
};

const FirstRunContext = createContext<FirstRun>(NOTHING_KNOWN);

export function useFirstRun(): FirstRun {
  return useContext(FirstRunContext);
}

/**
 * Whether a page speaks to a newcomer. True only once the steps are known too, so that what a first
 * visit adds to the page arrives at once.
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
 * While `shown`, the page says the next step itself. Known before it is painted, so the sidebar row
 * never asks for the same beside it.
 */
export function useGuideOnPage(shown: boolean): void {
  const { showOnPage } = useFirstRun();
  useLayoutEffect(() => (shown ? showOnPage() : undefined), [shown, showOnPage]);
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
   * The page is kept mounted out of sight under a phone's open task list, and so is what it says of
   * the next step.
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
  const [onPage, showOnPage] = useReaders();
  const settled = history?.count === 2;
  const newcomer = history?.count === 0;
  const guided = history != null && !settled;
  const tracked = (guided && !skipped) || watched;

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
    return onModelConnectionsChanged(() => setConnectionsChanged((count) => count + 1));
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
    return firstRunSteps(config, started);
  }, [config, history]);
  // While the deployment's GitHub App is down no task can start, and nothing else is worth asking.
  const paused = config?.github_load_status === 'unavailable';
  const next = guided && !paused ? steps?.find((item) => !item.done) : undefined;

  const step = useMemo((): FirstRunStep | null => {
    if (skipped || !steps || !next) return null;
    return {
      next: next.id,
      done: steps.filter((item) => item.done).length,
      total: steps.length,
      ...(next.enable && { enable: true as const }),
    };
  }, [skipped, steps, next]);
  // A newcomer always has the first task ahead, before the steps are known too.
  const hidden = skipped && (newcomer || next !== undefined);

  const value = useMemo(
    (): FirstRun => ({
      newcomer,
      asking: history === undefined,
      onlyThreadId: history?.count === 1 ? history.onlyThreadId : null,
      step,
      steps,
      skip,
      hidden,
      show,
      onPage: onPage && !pageHidden,
      showOnPage,
      watch,
      configRead,
    }),
    [
      newcomer,
      history,
      step,
      steps,
      skip,
      hidden,
      show,
      onPage,
      pageHidden,
      showOnPage,
      watch,
      configRead,
    ],
  );

  return <FirstRunContext.Provider value={value}>{children}</FirstRunContext.Provider>;
}
