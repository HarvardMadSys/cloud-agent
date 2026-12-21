// The browser's session is one HttpOnly cookie that the control plane sets
// (`cloud_agent/accounts/session_cookie.py`): `__Host-cloud_agent_local_session`
// wherever it is Secure, `cloud_agent_local_session` in development over plain
// HTTP. Script cannot read it, but a request for a page carries it whenever the
// API shares the page's origin, so the server rendering the page can tell
// whether the browser holds any session at all. Only that: a cookie it holds may
// name an ended session, which only the control plane can say.
//
// `tests/unit/test_frontend_session_cookie.py` keeps these names equal to the
// control plane's. A name that drifted would read every signed-in browser as
// holding no session.

/** The names the control plane sets the session cookie under. */
export const SESSION_COOKIE_NAMES = [
  '__Host-cloud_agent_local_session',
  'cloud_agent_local_session',
] as const;

/** The part of a request's cookies this needs: `next/headers`' `cookies()` has it. */
export interface CookieNames {
  has(name: string): boolean;
}

/**
 * Whether the request for a page may carry a session.
 *
 * False only where the answer is certain: the browser API is on the page's own
 * origin (`apiBase` empty or the relative `/api`), so its cookie comes with the
 * page's request, and the request carries neither name. An API on another
 * origin keeps its cookie to itself, so there the page cannot tell.
 */
export function maySendSession(cookies: CookieNames, apiBase: string): boolean {
  const sameOrigin = !apiBase || (apiBase.startsWith('/') && !apiBase.startsWith('//'));
  if (!sameOrigin) return true;
  return SESSION_COOKIE_NAMES.some((name) => cookies.has(name));
}
