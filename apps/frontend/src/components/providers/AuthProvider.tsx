'use client';

// Session state for the app.
//
// Sign-in establishes an HttpOnly cookie. Identity and current admission are
// read through /v1/session/me; no password or token is retained by this
// provider.
//
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { clearComposerDrafts } from '@/components/features/agents/composer/useComposerDraft';
import { clearSideChatDrafts } from '@/components/features/agents/conversation/sideChatStorage';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { ACCOUNT_SWITCHED_EVENT, AUTH_EXPIRED_EVENT, pinAccount } from '@/lib/api/client';
import { announceSession, listenForSession } from '@/lib/auth/sessionSync';
import { APIError } from '@/lib/utils/errors';
import {
  endSession,
  getSessionUser,
  type AgentAccessApi,
  type AgentPermission,
  type SessionUserApi,
} from '@/lib/api/session';

type User = SessionUserApi;

/** Admit only the documented identity fields. */
function sessionIdentity(me: SessionUserApi): User {
  return {
    id: me.id,
    agent_access: me.agent_access,
    email: me.email,
    waitlist: me.waitlist,
    identity: me.identity,
    is_local_admin: me.is_local_admin,
  };
}

interface AuthState {
  isAuthenticated: boolean;
  loading: boolean;
  user: User | null;
  error?: 'unavailable' | 'configuration' | 'invalid_response' | null;
  /**
   * The HTTP status that answered the failed read, or null when no answer
   * came: no network, the service down, or a retry that timed out. The admin
   * console uses it to tell a refused session (403) from a service it cannot
   * reach.
   */
  errorStatus?: number | null;
}

interface AuthContextValue {
  state: AuthState;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  /**
   * Read the session again after a failed read without passing through the
   * loading state, so the page that reports the failure stays on screen while
   * it asks. A read that takes longer than `RETRY_TIMEOUT_MS` counts as no
   * answer.
   */
  retrySession: () => Promise<void>;
  /**
   * True once this tab finds its session now belongs to a different account
   * than the one it was showing — another tab switched the browser's Agents
   * session — until `acknowledgeSessionSwitch` says the tab has dealt with it.
   * State rather than an event: the switch passes through the loading state,
   * which unmounts the pages that would hear an event.
   */
  sessionSwitched: boolean;
  acknowledgeSessionSwitch: () => void;
  /**
   * True while the read of the session that loading the page started is
   * unanswered, and the request for the page carried no session cookie. That
   * read can only find nobody signed in (or fail), so a page may show its
   * signed-out view without waiting for it. False once it answers, and from
   * any other read on: that one may follow a sign-in the page's request knew
   * nothing of, such as another tab's.
   */
  noSessionCookie: boolean;
}

export function hasAgentPermission(
  access: AgentAccessApi | null | undefined,
  required: AgentPermission,
): boolean {
  if (!access || access.allowed !== true || !Array.isArray(access.permissions)) return false;
  const permissions = access.permissions;
  if (
    permissions.some((permission) => permission !== 'agent.use' && permission !== 'agent.admin') ||
    new Set(permissions).size !== permissions.length ||
    !permissions.includes('agent.use')
  ) {
    return false;
  }
  return permissions.includes(required);
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** How often looking at a tab again may re-check its session. */
const RECHECK_INTERVAL_MS = 5_000;

/** How long `retrySession` waits for an answer. */
export const RETRY_TIMEOUT_MS = 10_000;

const SIGNED_OUT: AuthState = { isAuthenticated: false, loading: false, user: null };

/** What a session read that failed with `error` leaves in the state. */
function failedRead(error: unknown): AuthState {
  // Do not retain permissions or mistake an outage for an expired session.
  const category =
    error instanceof APIError &&
    (error.code === 'agent_configuration_error' || error.statusCode === 404)
      ? 'configuration'
      : error instanceof APIError && error.code === 'invalid_session_response'
        ? 'invalid_response'
        : 'unavailable';
  const errorStatus = error instanceof APIError ? (error.statusCode ?? null) : null;
  return { ...SIGNED_OUT, error: category, errorStatus };
}

export function AuthProvider({
  children,
  sessionCookie = true,
}: {
  children: React.ReactNode;
  /**
   * Whether the request for this page may have carried a session cookie, as
   * the server rendering it saw. Unknown counts as yes.
   */
  sessionCookie?: boolean;
}) {
  const accountId = useRef<string | undefined>(undefined);
  // Bumped by every read of the session and every sign-out this tab makes. A
  // reply to an older read describes a session that may no longer stand — a
  // sign-out or switch since then has the last word — so it is dropped.
  const sessionEpoch = useRef(0);
  // Whether the latest read is still unanswered.
  const reading = useRef(false);
  const [state, setState] = useState<AuthState>({
    isAuthenticated: false,
    loading: true,
    user: null,
  });
  const [sessionSwitched, setSessionSwitched] = useState(false);
  const [noSessionCookie, setNoSessionCookie] = useState(!sessionCookie);
  // The epoch of the read that loading the page started.
  const loadRead = useRef(0);
  const acknowledgeSessionSwitch = useCallback(() => setSessionSwitched(false), []);

  // `quiet` keeps what the page shows, a failure included, until the answer.
  const readSession = useCallback(async (quiet: boolean) => {
    const epoch = ++sessionEpoch.current;
    if (epoch !== loadRead.current) setNoSessionCookie(false);
    reading.current = true;
    if (!quiet) setState((previous) => ({ ...previous, loading: true, error: null }));
    const timeout = quiet ? new AbortController() : undefined;
    const timer = timeout && setTimeout(() => timeout.abort(), RETRY_TIMEOUT_MS);
    try {
      const me = await getSessionUser(timeout?.signal);
      if (epoch !== sessionEpoch.current) return;
      reading.current = false;
      setNoSessionCookie(false);
      if (!me) {
        clearAccountResources();
        accountId.current = undefined;
        setState(SIGNED_OUT);
        return;
      }
      const previous = accountId.current;
      if (previous !== me.id) {
        clearAccountResources();
        announceSession(me.id);
        if (previous !== undefined) setSessionSwitched(true);
      }
      accountId.current = me.id;
      pinAccount(me.id);
      setState({
        isAuthenticated: true,
        loading: false,
        user: sessionIdentity(me),
      });
    } catch (error) {
      if (epoch !== sessionEpoch.current) return;
      reading.current = false;
      setNoSessionCookie(false);
      clearAccountResources();
      accountId.current = undefined;
      setState(failedRead(error));
    } finally {
      clearTimeout(timer);
    }
  }, []);
  const refreshUser = useCallback(() => readSession(false), [readSession]);
  const retrySession = useCallback(() => readSession(true), [readSession]);

  useEffect(() => {
    loadRead.current = sessionEpoch.current + 1;
    refreshUser().catch((error) => {
      console.error('Failed to refresh user:', error);
    });
  }, [refreshUser]);

  // Whether the cookie still names the account this tab shows, asked without
  // the loading state a full refresh shows, and acted on only when it does not.
  const lastCheck = useRef(0);
  const checkEpoch = useRef(0);
  const checkSession = useCallback(async () => {
    lastCheck.current = Date.now();
    const epoch = sessionEpoch.current;
    const check = ++checkEpoch.current;
    try {
      const me = await getSessionUser();
      if (epoch !== sessionEpoch.current || check !== checkEpoch.current || reading.current) return;
      if ((me?.id ?? undefined) !== accountId.current) await refreshUser();
      else if (me) {
        // Admission can change while identity stays the same. Apply the fresh
        // answer without unmounting the page or losing an edited draft.
        setState((previous) => ({ ...previous, user: sessionIdentity(me) }));
      }
    } catch {
      // An outage is not a different account; the next request will say so.
    }
  }, [refreshUser]);

  useEffect(
    () =>
      listenForSession(({ userId }) => {
        // A read still unanswered may have been asked before this change, and
        // its reply would undo it: ask again, and let only that reply stand.
        if (reading.current) void refreshUser();
        else if ((userId ?? undefined) !== accountId.current) void checkSession();
      }),
    [checkSession, refreshUser],
  );

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      if (Date.now() - lastCheck.current < RECHECK_INTERVAL_MS) return;
      void checkSession();
    };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onVisible);
    return () => {
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('focus', onVisible);
    };
  }, [checkSession]);

  useEffect(() => {
    const handleAuthExpired = () => {
      sessionEpoch.current += 1;
      reading.current = false;
      clearSideChatDrafts(state.user?.id);
      clearAccountResources();
      accountId.current = undefined;
      setState(SIGNED_OUT);
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
  }, [state.user?.id]);

  // The API refused a request of this tab's account because the browser
  // switched to another: read the session again, which notices the switch.
  useEffect(() => {
    const handleSwitched = () => void refreshUser();
    window.addEventListener(ACCOUNT_SWITCHED_EVENT, handleSwitched);
    return () => window.removeEventListener(ACCOUNT_SWITCHED_EVENT, handleSwitched);
  }, [refreshUser]);

  const logout = useCallback(async () => {
    // Signed out once the server has dropped the cookie, and not before. A
    // failed request leaves the session working, and a signed-out page over it
    // would hand this account to the next person at this browser. The caller
    // gets the failure and says so.
    await endSession();
    sessionEpoch.current += 1;
    reading.current = false;
    // Nor do the account's unsent drafts stay behind for that person.
    clearSideChatDrafts(state.user?.id);
    clearComposerDrafts(state.user?.id);
    clearAccountResources();
    accountId.current = undefined;
    setState(SIGNED_OUT);
    announceSession(null);
  }, [state.user?.id]);

  const value: AuthContextValue = {
    state,
    logout,
    refreshUser,
    retrySession,
    sessionSwitched,
    acknowledgeSessionSwitch,
    noSessionCookie,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** The signed-in account, for scoping what a component keeps; none outside the provider. */
export function useSignedInAccount(): string | undefined {
  return useContext(AuthContext)?.state.user?.id;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
}
