'use client';

import '@/styles/terminal.css';

import { useEffect, useId, useMemo, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { failure, say, type Message } from '@/lib/i18n/translate';
import {
  deleteAgentTerminal,
  keepAgentSignIn,
  listAgentTerminals,
  openAgentTerminal,
  type AgentTerminalApi,
  type OpenedTerminalStream,
  type TerminalAttachError,
} from '@/lib/api/agents';

import { SubscriptionSignIn, type SubscriptionSignInTarget } from './SubscriptionSignIn';
import { TerminalPane } from './TerminalPane';
import { loadTerminalRuntime } from './terminalRuntime';
import { ErrorText } from '@/components/ui/ErrorText';

// xterm's cell box for this pane's font (13px monospace, 1.25 line height),
// and the chrome around it: the pane's padding, borders and header, xterm's
// scrollbar, and the note under the panes. Both are first guesses:
// `fitAddon.fit()` measures for real once the pane mounts and corrects the
// server. Guessing close is still worth it — it is the difference between the
// first prompt painting at the right width and painting at 80 columns and
// reflowing.
const CELL_WIDTH_PX = 7.8;
const CELL_HEIGHT_PX = 16.25;
const PANE_CHROME_X_PX = 40;
const PANE_CHROME_Y_PX = 96;
const DEFAULT_SIZE = { rows: 24, cols: 80 };

function estimateSize(host: HTMLElement | null): { rows: number; cols: number } {
  if (!host?.clientWidth || !host.clientHeight) return DEFAULT_SIZE;
  return {
    cols: Math.min(
      400,
      Math.max(40, Math.floor((host.clientWidth - PANE_CHROME_X_PX) / CELL_WIDTH_PX)),
    ),
    rows: Math.min(
      200,
      Math.max(10, Math.floor((host.clientHeight - PANE_CHROME_Y_PX) / CELL_HEIGHT_PX)),
    ),
  };
}

/**
 * Whether a shell ended on its own. As on the sandbox manager, only that frees its slot:
 * one still closing, or whose cleanup failed, may still be running something.
 */
function hasExited(session: AgentTerminalApi, exited: ReadonlySet<string>): boolean {
  return session.state === 'exited' || exited.has(session.id);
}

function sameIds(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((id, index) => id === right[index]);
}

/** Where a terminal opened from the panel goes, and whether it runs a sign-in. */
interface Placement {
  mode: 'new' | 'split';
  paneIndex: number;
  signingIn: boolean;
}

/** An open request, and the workspace it was made for. */
interface OpenRequest {
  jobId: string;
  workspace: string;
  generation: number;
}

/**
 * `stream`, held in `held` for the pane that will read it. Taking it also
 * drops it from `held` while it is still the one held there, so the panel
 * never releases a stream a pane is reading.
 */
function handedOver(
  held: Map<string, OpenedTerminalStream>,
  id: string,
  stream: OpenedTerminalStream,
): OpenedTerminalStream {
  const handed: OpenedTerminalStream = {
    take() {
      if (held.get(id) === handed) held.delete(id);
      return stream.take();
    },
    release: () => stream.release(),
  };
  return handed;
}

/** The terminal a failed open made anyway: one a `TerminalAttachError` names. */
function madeBy(cause: unknown): string | undefined {
  return (cause as Partial<TerminalAttachError> | null)?.terminalId;
}

/** Delete a terminal opened for a workspace the panel has left since. */
function deleteAbandoned(jobId: string, terminalId: string) {
  void deleteAgentTerminal(jobId, terminalId).catch(() => {
    // The old workspace may already have been reclaimed.
  });
}

interface TerminalWorkspaceProps {
  jobId: string;
  /**
   * The workspace the terminals belong to. Every turn of a chat is its own
   * job, but the turns share one workspace and its terminals, so a new turn
   * must not reset them. Defaults to the job.
   */
  workspaceKey?: string;
  active: boolean;
  ready?: boolean;
  /**
   * The chat runs its agent on the owner's own subscription: offer the sign-in
   * that runs the agent's own login, as the chat's agent, in a terminal here.
   */
  signIn?: SubscriptionSignInTarget;
  /**
   * A sign-in the page asked for, such as the one on a turn that failed for
   * want of it: started here once a terminal can open, then reported handled.
   */
  signInRequest?: number;
  onSignInRequestHandled?: (request: number) => void;
  /**
   * A sign-in opened here succeeded: the login it runs exited 0. Where the
   * sign-in is kept, called once it is (or could not be) kept for the
   * owner's other chats.
   */
  onSignedIn?: () => void;
}

export function TerminalWorkspace({
  jobId,
  workspaceKey = jobId,
  active,
  ready = true,
  signIn,
  signInRequest,
  onSignInRequestHandled,
  onSignedIn,
}: TerminalWorkspaceProps) {
  const t = useT();
  const [sessions, setSessions] = useState<AgentTerminalApi[]>([]);
  const [exitedIds, setExitedIds] = useState<ReadonlySet<string>>(() => new Set());
  // The sandbox manager's limits, unknown (and so not applied here) until the
  // listing answers. The sandbox manager enforces its own regardless.
  const [maxSessions, setMaxSessions] = useState(Number.POSITIVE_INFINITY);
  const [maxInputBytes, setMaxInputBytes] = useState<number | undefined>();
  const [visibleIds, setVisibleIds] = useState<string[]>([]);
  // The pane someone just opened or picked, which takes keyboard focus.
  const [focusId, setFocusId] = useState<string | null>(null);
  const workspaceId = useId();
  const focusTabRef = useRef<{ paneIndex: number; terminalId: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  // The workspace whose listing has answered, so that its cap is known.
  const [listedWorkspace, setListedWorkspace] = useState<string | null>(null);
  // Translated as it is shown, so the listing below needs no `t`, and a
  // change of language says a failure already on screen again.
  const [error, setError] = useState<Message | null>(null);
  const loadedWorkspaceRef = useRef<string | null>(null);
  const currentWorkspaceRef = useRef(workspaceKey);
  const workspaceGenerationRef = useRef(0);
  const jobIdRef = useRef(jobId);
  jobIdRef.current = jobId;
  const mountedRef = useRef(false);
  const sectionRef = useRef<HTMLElement | null>(null);
  // The sign-in terminals opened here, until they exit.
  const signInIdsRef = useRef(new Set<string>());
  const handledSignInRef = useRef<number | undefined>(undefined);
  // The stream each terminal opened here came with, until the first pane that
  // shows it takes it. Released, if no pane took it, once the terminal is gone
  // or this unmounts.
  const openedRef = useRef(new Map<string, OpenedTerminalStream>());

  useEffect(() => {
    mountedRef.current = true;
    const opened = openedRef.current;
    return () => {
      mountedRef.current = false;
      for (const stream of opened.values()) stream.release();
      opened.clear();
    };
  }, []);

  function requestIsCurrent(requestWorkspace: string, generation: number): boolean {
    return (
      mountedRef.current &&
      currentWorkspaceRef.current === requestWorkspace &&
      workspaceGenerationRef.current === generation
    );
  }

  useEffect(() => {
    currentWorkspaceRef.current = workspaceKey;
    workspaceGenerationRef.current += 1;
    setSessions([]);
    setExitedIds(new Set());
    setMaxSessions(Number.POSITIVE_INFINITY);
    setMaxInputBytes(undefined);
    setVisibleIds([]);
    setFocusId(null);
    focusTabRef.current = null;
    setError(null);
    setLoadFailed(false);
    setListedWorkspace(null);
    setLoading(false);
    setBusy(false);
    loadedWorkspaceRef.current = null;
  }, [workspaceKey]);

  useEffect(() => {
    // The click that needs these has not happened yet; the fetch belongs
    // beside the create request, not after it.
    if (active) {
      // Prefetch is best effort. A pane reports its own load failure and a
      // later open can retry after the network recovers.
      void loadTerminalRuntime().catch(() => {});
    }
  }, [active]);

  // Keep the panes pointing at terminals that still exist, and keep one open
  // while any do. A terminal that is gone needs its opened stream no more.
  useEffect(() => {
    const opened = openedRef.current;
    for (const [id, stream] of opened) {
      if (sessions.some((session) => session.id === id)) continue;
      stream.release();
      opened.delete(id);
    }
    setVisibleIds((current) => {
      const available = new Set(sessions.map((session) => session.id));
      const next = current.filter((id) => available.has(id));
      if (next.length === 0 && sessions.length > 0) next.push(sessions[0].id);
      return sameIds(next, current) ? current : next;
    });
  }, [sessions]);

  useEffect(() => {
    if (!active || !ready || loadFailed || loadedWorkspaceRef.current === workspaceKey) return;
    const requestWorkspace = workspaceKey;
    const generation = workspaceGenerationRef.current;
    loadedWorkspaceRef.current = requestWorkspace;
    setLoading(true);
    void listAgentTerminals(jobId)
      .then((response) => {
        if (!requestIsCurrent(requestWorkspace, generation)) return;
        const items = response.terminals;
        setMaxInputBytes(response.max_input_bytes);
        setMaxSessions(response.max_sessions);
        setListedWorkspace(requestWorkspace);
        setSessions((current) => {
          const listed = new Set(items.map((item) => item.id));
          // Creating no longer waits for this request, so a terminal opened
          // while it was in flight is legitimately absent from its answer.
          return [...items, ...current.filter((session) => !listed.has(session.id))];
        });
        setVisibleIds((current) =>
          current.length ? current : items.length ? [items[0].id] : current,
        );
        // Opening the panel shows a terminal ready to type into, unless one
        // opened meanwhile already has that claim.
        if (items.length) setFocusId((focused) => focused ?? items[0].id);
      })
      .catch((cause: unknown) => {
        if (requestIsCurrent(requestWorkspace, generation)) {
          loadedWorkspaceRef.current = null;
          setLoadFailed(true);
          setError(failure(cause, 'terminal.loadFailed'));
        }
      })
      .finally(() => {
        if (requestIsCurrent(requestWorkspace, generation)) setLoading(false);
      });
  }, [active, jobId, loadFailed, ready, workspaceKey]);

  const visible = useMemo(
    () => visibleIds.map((id) => sessions.find((session) => session.id === id)).filter(Boolean),
    [sessions, visibleIds],
  ) as AgentTerminalApi[];

  useEffect(() => {
    // Selecting another shell remounts its pane. Restore keyboard navigation
    // to its tab after that commit, without moving focus into the shell.
    const target = focusTabRef.current;
    if (!target) return;
    focusTabRef.current = null;
    document
      .getElementById(`${workspaceId}-pane-${target.paneIndex}-tab-${target.terminalId}`)
      ?.focus();
  }, [visibleIds, workspaceId]);

  // A shell that has ended keeps its tab for its output, but not its slot.
  const occupied = sessions.filter((session) => !hasExited(session, exitedIds)).length;
  const awaitingInitialLoad =
    active && !loadFailed && (!ready || loadedWorkspaceRef.current !== workspaceKey);
  // Two different waits, and only one of them is a precondition.
  //
  // The initial listing is not: it answers "which terminals already exist",
  // and it is a full round trip, so gating the first click on it made the
  // click wait for an answer it did not need. The cap is still enforced here
  // once the listing lands, and by the sandbox manager regardless.
  //
  // Workspace readiness is. There is no container to open a PTY in until the
  // job reports `workspace_ready`, so a create issued before then fails at the
  // sandbox manager — which is what happened when this gate was removed along with the
  // other one. The button stays visible and disabled rather than absent: the
  // wait is short and aiming at a control that is about to work beats hunting
  // for one that is not there yet.
  const canCreate = ready && !loadFailed && occupied < maxSessions;

  function retryLoad() {
    loadedWorkspaceRef.current = null;
    setError(null);
    setLoadFailed(false);
  }

  /** Show the terminal a click opened: in the pane it was opened from, focused. */
  function show(session: AgentTerminalApi, { mode, paneIndex, signingIn }: Placement) {
    if (signingIn) signInIdsRef.current.add(session.id);
    setSessions((current) => {
      if (current.some((candidate) => candidate.id === session.id)) return current;
      const next = [...current, session];
      // The sandbox manager made room the same way: the oldest ended shells go first.
      while (next.length > maxSessions) {
        const index = next.findIndex((candidate) => hasExited(candidate, exitedIds));
        if (index < 0) break;
        next.splice(index, 1);
      }
      return next;
    });
    setVisibleIds((current) => {
      if (mode === 'split') {
        return current.length > 0 ? [current[0], session.id] : [session.id];
      }
      if (current.length > 1) {
        const next = [...current];
        next[paneIndex] = session.id;
        return next;
      }
      return [session.id];
    });
    setFocusId(session.id);
  }

  /**
   * After a failed open, list the workspace's terminals. Those new to the panel
   * join its tabs, no pane or focus moves, and the failure stands, as it does
   * when the listing fails too. An open whose attach failed after its create
   * names the terminal it made, which stays listed: that one is shown as an
   * opened terminal is, but attaches as a listed one does, and the failure is
   * withdrawn.
   */
  async function recoverFailedOpen(cause: unknown, request: OpenRequest, placement: Placement) {
    let listed: AgentTerminalApi[];
    try {
      listed = (await listAgentTerminals(request.jobId)).terminals;
    } catch {
      return;
    }
    if (!requestIsCurrent(request.workspace, request.generation)) return;
    const named = madeBy(cause);
    const made = listed.find((terminal) => terminal.id === named);
    const others = listed.filter((terminal) => terminal !== made);
    setSessions((current) => {
      const fresh = others.filter((terminal) => !current.some(({ id }) => id === terminal.id));
      return fresh.length ? [...current, ...fresh] : current;
    });
    if (!made) return;
    setError(null);
    show(made, placement);
  }

  async function create(mode: 'new' | 'split', paneIndex = 0, signingIn = false) {
    if (!canCreate || busy) return;
    const request = { jobId, workspace: workspaceKey, generation: workspaceGenerationRef.current };
    const isCurrent = () => requestIsCurrent(request.workspace, request.generation);
    const placement = { mode, paneIndex, signingIn };
    setBusy(true);
    setError(null);
    try {
      // The terminal and its stream in one round trip: its pane reads this
      // stream first, and reconnects as it would to any terminal.
      const { terminal: session, stream } = await openAgentTerminal(
        request.jobId,
        estimateSize(sectionRef.current),
        { signIn: signingIn },
      );
      if (!isCurrent()) {
        stream.release();
        deleteAbandoned(request.jobId, session.id);
        return;
      }
      openedRef.current.set(session.id, handedOver(openedRef.current, session.id, stream));
      show(session, placement);
    } catch (cause: unknown) {
      if (isCurrent()) {
        setError(failure(cause, 'terminal.createFailed'));
        // The panel stays busy until it knows whether the terminal was made.
        await recoverFailedOpen(cause, request, placement);
      } else {
        // The panel has left: a terminal the open made before its attach
        // failed is as abandoned as one a stale open that succeeded made.
        const made = madeBy(cause);
        if (made) deleteAbandoned(request.jobId, made);
      }
    } finally {
      if (isCurrent()) setBusy(false);
    }
  }

  /**
   * Show the sign-in still running here, or start one. Two logins at once
   * would race for the same callback and the same login file. False when
   * neither can happen yet.
   */
  function signInHere(): boolean {
    const open = sessions.find(
      (session) => signInIdsRef.current.has(session.id) && !hasExited(session, exitedIds),
    );
    if (open) {
      const pane = visibleIds.indexOf(open.id);
      select(pane < 0 ? 0 : pane, open.id, 'terminal');
      return true;
    }
    if (!canCreate || busy) return false;
    void create('new', 0, true);
    return true;
  }

  // A sign-in the page asked for starts once, as soon as it can: after this
  // workspace's listing has answered, so that its cap is known, and while a
  // slot is free.
  const startSignIn = useRef(signInHere);
  startSignIn.current = signInHere;
  const offersSignIn = Boolean(signIn);
  const listed = listedWorkspace === workspaceKey;
  useEffect(() => {
    if (signInRequest === undefined || handledSignInRef.current === signInRequest) return;
    if (!offersSignIn || !listed || !startSignIn.current()) return;
    handledSignInRef.current = signInRequest;
    onSignInRequestHandled?.(signInRequest);
  }, [
    signInRequest,
    offersSignIn,
    listed,
    canCreate,
    busy,
    sessions,
    exitedIds,
    onSignInRequestHandled,
  ]);

  async function kill(terminalId: string) {
    if (busy) return;
    const requestJobId = jobId;
    const requestWorkspace = workspaceKey;
    const generation = workspaceGenerationRef.current;
    setBusy(true);
    setError(null);
    // A login closed before it finished is no sign-in, whatever it reports as
    // it ends, including while the close is still on its way.
    const signingIn = signInIdsRef.current.delete(terminalId);
    try {
      await deleteAgentTerminal(requestJobId, terminalId);
      if (!requestIsCurrent(requestWorkspace, generation)) return;
      setSessions((current) => current.filter((session) => session.id !== terminalId));
    } catch (cause: unknown) {
      // Not closed after all: it is still the login it was.
      if (signingIn) signInIdsRef.current.add(terminalId);
      if (!requestIsCurrent(requestWorkspace, generation)) return;
      try {
        const refreshed = (await listAgentTerminals(requestJobId)).terminals;
        if (!requestIsCurrent(requestWorkspace, generation)) return;
        if (!refreshed.some((session) => session.id === terminalId)) {
          setSessions(refreshed);
          return;
        }
      } catch {
        // Preserve the original kill error when reconciliation is unavailable,
        // unless the owner has moved to another workspace while it was out.
        if (!requestIsCurrent(requestWorkspace, generation)) return;
      }
      setError(failure(cause, 'terminal.killFailed'));
    } finally {
      if (requestIsCurrent(requestWorkspace, generation)) setBusy(false);
    }
  }

  /**
   * Keep the new sign-in for the owner's other chats at once, then report it:
   * a message sent again after it starts with the sign-in kept. A sign-in not
   * kept here is kept at the end of the chat's next turn.
   */
  function signedInHere() {
    if (!signIn?.kept) {
      onSignedIn?.();
      return;
    }
    // Reported only to the chat whose sign-in it was: not after a move to
    // another chat, nor once this tab has gone.
    const requestWorkspace = currentWorkspaceRef.current;
    const generation = workspaceGenerationRef.current;
    void keepAgentSignIn(jobIdRef.current)
      .catch(() => false)
      .then(() => {
        if (requestIsCurrent(requestWorkspace, generation)) onSignedIn?.();
      });
  }

  function exited(terminalId: string, exitCode: number) {
    setExitedIds((current) =>
      current.has(terminalId) ? current : new Set(current).add(terminalId),
    );
    const signedIn = signInIdsRef.current.delete(terminalId);
    if (exitCode !== 0) return;
    // A sign-in terminal runs only the agent's login, which exits 0 once it succeeds.
    if (signedIn) signedInHere();
    // `exit` or Ctrl-D closes the terminal, as it would close a terminal
    // window. A shell that failed or was stopped stays open so its last
    // words can be read.
    setSessions((current) => current.filter((session) => session.id !== terminalId));
    void deleteAgentTerminal(jobIdRef.current, terminalId).catch(() => {
      // It has already exited; the sandbox manager reaps what this cannot close.
    });
  }

  function select(paneIndex: number, terminalId: string, focus: 'terminal' | 'tab') {
    focusTabRef.current = focus === 'tab' ? { paneIndex, terminalId } : null;
    setVisibleIds((current) => {
      const next = [...current];
      const otherPane = paneIndex === 0 ? 1 : 0;
      if (next[otherPane] === terminalId) {
        next[otherPane] = next[paneIndex];
      }
      next[paneIndex] = terminalId;
      return next;
    });
    setFocusId(focus === 'terminal' ? terminalId : null);
  }

  return (
    <section
      ref={sectionRef}
      aria-label={t('terminal.region')}
      className="flex h-full min-h-0 flex-col overflow-y-auto"
    >
      <SubscriptionSignIn
        signIn={signIn}
        canCreate={canCreate}
        busy={busy}
        onSignIn={() => {
          signInHere();
        }}
      />
      {error ? (
        <ErrorText
          role="alert"
          className="mb-2 shrink-0 rounded-lg bg-red-50 dark:bg-red-500/10 px-3 py-2 text-xs"
        >
          {say(t, error)}
          {/* A terminal opened while the listing was out hides the empty
              state's Retry, and nothing more opens until the listing lands. */}
          {loadFailed && visible.length ? (
            <button type="button" onClick={retryLoad} className="ml-2 underline">
              {t('common.retry')}
            </button>
          ) : null}
        </ErrorText>
      ) : null}
      {visible.length ? (
        <div
          className={`grid min-h-0 flex-1 auto-rows-[minmax(16rem,1fr)] gap-2 overflow-y-auto ${
            visible.length === 2
              ? 'grid-cols-[repeat(auto-fit,minmax(min(100%,24rem),1fr))]'
              : 'grid-cols-1'
          }`}
        >
          {visible.map((terminal, paneIndex) => (
            <TerminalPane
              key={`${paneIndex}-${terminal.id}`}
              jobId={jobId}
              terminal={terminal}
              openedStream={openedRef.current.get(terminal.id)}
              sessions={sessions}
              exitedIds={exitedIds}
              paneIndex={paneIndex}
              idPrefix={`${workspaceId}-pane-${paneIndex}`}
              ready={ready}
              autoFocus={terminal.id === focusId}
              canCreate={canCreate}
              canSplit={canCreate && visible.length < 2}
              busy={busy}
              maxInputBytes={maxInputBytes}
              onSelect={(terminalId, focus) => select(paneIndex, terminalId, focus)}
              onNew={() => void create('new', paneIndex)}
              onSplit={() => void create('split')}
              onKill={() => void kill(terminal.id)}
              onExit={exited}
            />
          ))}
        </div>
      ) : (
        <div className="flex min-h-80 flex-1 flex-col items-center justify-center rounded-xl border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 px-6 text-center shadow-sm">
          <span className="mb-3 rounded-lg border border-gray-200 dark:border-white/10 p-2 text-gray-500 dark:text-gray-400">
            <svg aria-hidden="true" className="h-5 w-5" fill="none" viewBox="0 0 24 24">
              <rect
                x="3.5"
                y="4"
                width="17"
                height="16"
                rx="2"
                stroke="currentColor"
                strokeWidth="1.6"
              />
              <path
                d="m7 9 3 3-3 3m5 0h4"
                stroke="currentColor"
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth="1.6"
              />
            </svg>
          </span>
          <p className="text-sm font-medium text-gray-800 dark:text-gray-200">
            {t(loading || awaitingInitialLoad ? 'terminal.loading' : 'terminal.none')}
          </p>
          <p className="mt-1 max-w-sm text-xs leading-5 text-secondary">
            {t('terminal.emptyNote')}
          </p>
          {loadFailed ? (
            <button
              type="button"
              onClick={retryLoad}
              className="mt-4 inline-flex items-center rounded-md border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 px-3 py-2 text-xs font-medium text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-white/5"
            >
              {t('common.retry')}
            </button>
          ) : (
            <button
              type="button"
              aria-label={t('terminal.new')}
              onClick={() => void create('new')}
              disabled={!canCreate || busy}
              className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-gray-900 dark:bg-gray-100 px-3 py-2 text-xs font-medium text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white disabled:opacity-50"
            >
              <span aria-hidden="true" className="text-base leading-none">
                +
              </span>
              {t(busy ? 'terminal.starting' : 'terminal.new')}
            </button>
          )}
        </div>
      )}
      {visible.length ? (
        <p className="mt-2 shrink-0 px-1 text-[12px] leading-4 text-secondary">
          {t('terminal.note')}
        </p>
      ) : null}
    </section>
  );
}
