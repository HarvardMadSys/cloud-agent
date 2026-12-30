'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { ACCOUNT_SWITCHED_EVENT, AUTH_EXPIRED_EVENT, pinAccount } from '@/lib/api/client';
import {
  announceSession,
  announceSignOut,
  listenForSession,
  listenForSignOut,
} from '@/lib/auth/sessionSync';
import { sessionIdentity } from '@/lib/auth/sessionUser';
import { APIError } from '@/lib/utils/errors';
import {
  endSession,
  getSessionUser,
  type AgentAccessApi,
  type AgentPermission,
  type SessionUserApi,
} from '@/lib/api/session';

interface AuthState {
  isAuthenticated: boolean;
  loading: boolean;
  user: SessionUserApi | null;
  error?: 'unavailable' | 'configuration' | 'invalid_response' | null;
  /** HTTP status of the failed read, or null when no answer came. */
  errorStatus?: number | null;
}

interface AuthContextValue {
  state: AuthState;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  /** Read the session again after a failure without passing through the loading state. */
  retrySession: () => Promise<void>;
  /**
   * True once this tab finds another tab switched the browser's session to a different account.
   * State, not an event: the switch passes through loading, which unmounts the listeners.
   */
  sessionSwitched: boolean;
  acknowledgeSessionSwitch: () => void;
  /**
   * True while the page load's own session read is unanswered and the page request carried no
   * session, so signed-out content may show without waiting.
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

const RECHECK_INTERVAL_MS = 5_000;

export const RETRY_TIMEOUT_MS = 10_000;

const SIGNED_OUT: AuthState = { isAuthenticated: false, loading: false, user: null };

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
  initialUser,
  onSessionChange,
  onExpired,
  onSignOut,
  onSignOutElsewhere,
}: {
  children: React.ReactNode;
  /**
   * Whether the page request may have carried a session cookie that still stands. Unknown counts as
   * yes.
   */
  sessionCookie?: boolean;
  /**
   * The account the control plane named for the page request, asked by the server that rendered the
   * page. The page opens signed in to it and asks again without passing through loading.
   */
  initialUser?: SessionUserApi;
  /**
   * These drop what the browser holds of an account, before the page shows another state. They must
   * stay the same functions: a new one makes the session be read again.
   */
  onSessionChange?: () => void;
  onExpired?: (accountId?: string) => void;
  onSignOut?: (accountId?: string) => void;
  /** For each account that signs out in another tab of this browser. */
  onSignOutElsewhere?: (accountId: string) => void;
}) {
  const accountId = useRef<string | undefined>(initialUser?.id);
  // Bumped by every session read and sign-out: a reply to an older read is dropped.
  const sessionEpoch = useRef(0);
  const reading = useRef(false);
  const [state, setState] = useState<AuthState>(() =>
    initialUser
      ? { isAuthenticated: true, loading: false, user: sessionIdentity(initialUser) }
      : { isAuthenticated: false, loading: true, user: null },
  );
  const [sessionSwitched, setSessionSwitched] = useState(false);
  const [noSessionCookie, setNoSessionCookie] = useState(!sessionCookie);
  // The epoch of the read that loading the page started.
  const loadRead = useRef(0);
  const acknowledgeSessionSwitch = useCallback(() => setSessionSwitched(false), []);

  // `quiet` keeps what the page shows until the answer.
  const readSession = useCallback(
    async (quiet: boolean) => {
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
          onSessionChange?.();
          accountId.current = undefined;
          setState(SIGNED_OUT);
          return;
        }
        const previous = accountId.current;
        if (previous !== me.id) {
          onSessionChange?.();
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
        onSessionChange?.();
        accountId.current = undefined;
        setState(failedRead(error));
      } finally {
        clearTimeout(timer);
      }
    },
    [onSessionChange],
  );
  const refreshUser = useCallback(() => readSession(false), [readSession]);
  const retrySession = useCallback(() => readSession(true), [readSession]);

  // Ask whether the cookie still names this tab's account, without the loading state.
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
        // Admission can change while identity stays the same.
        setState((previous) => ({ ...previous, user: sessionIdentity(me) }));
      }
    } catch {
      // An outage is not a different account.
    }
  }, [refreshUser]);

  // Before any effect of the page can send a request, and never on the server, where the pin would
  // be every reader's.
  useLayoutEffect(() => {
    if (accountId.current !== undefined) pinAccount(accountId.current);
  }, []);

  useEffect(() => {
    if (accountId.current !== undefined) {
      // The page is already open as this account. It may have been left since the server asked.
      announceSession(accountId.current);
      void checkSession();
      return;
    }
    loadRead.current = sessionEpoch.current + 1;
    refreshUser().catch((error) => {
      console.error('Failed to refresh user:', error);
    });
  }, [checkSession, refreshUser]);

  useEffect(
    () =>
      listenForSession(({ userId }) => {
        // The unanswered read may predate this change, so only a new reply may stand.
        if (reading.current) void refreshUser();
        else if ((userId ?? undefined) !== accountId.current) void checkSession();
      }),
    [checkSession, refreshUser],
  );

  useEffect(
    () =>
      listenForSignOut((userIds) => {
        for (const id of userIds) onSignOutElsewhere?.(id);
        // Its page goes at once, so that nothing more is typed in it.
        if (userIds.some((id) => id === accountId.current)) void refreshUser();
      }),
    [refreshUser, onSignOutElsewhere],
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
      onExpired?.(state.user?.id);
      onSessionChange?.();
      accountId.current = undefined;
      setState(SIGNED_OUT);
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleAuthExpired);
  }, [state.user?.id, onExpired, onSessionChange]);

  useEffect(() => {
    const handleSwitched = () => void refreshUser();
    window.addEventListener(ACCOUNT_SWITCHED_EVENT, handleSwitched);
    return () => window.removeEventListener(ACCOUNT_SWITCHED_EVENT, handleSwitched);
  }, [refreshUser]);

  const logout = useCallback(async () => {
    // Only signed out once the server dropped the cookie: a signed-out page over a live session
    // would hand the account to the next person at this browser.
    await endSession();
    sessionEpoch.current += 1;
    reading.current = false;
    const userId = state.user?.id;
    onSignOut?.(userId);
    onSessionChange?.();
    accountId.current = undefined;
    setState(SIGNED_OUT);
    if (userId) announceSignOut([userId]);
    announceSession(null);
  }, [state.user?.id, onSignOut, onSessionChange]);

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

/** The signed-in account id; undefined outside the provider. */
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
