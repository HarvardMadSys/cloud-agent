// The browser's session is one HttpOnly cookie (`cloud_agent/accounts/session_cookie.py`), named
// `__Host-…` wherever it is Secure. The server rendering a page can tell only whether the browser
// holds one: it may name an ended session.
//
// `tests/unit/test_frontend_session_cookie.py` keeps these names equal to the control plane's.

export const SESSION_COOKIE_NAMES = [
  '__Host-cloud_agent_local_session',
  'cloud_agent_local_session',
] as const;

export interface CookieNames {
  has(name: string): boolean;
}

/**
 * Whether the request for a page may carry a session. False only when the browser API is on the
 * page's own origin (`apiBase` empty or relative) and the request carries neither name: an API on
 * another origin keeps its cookie to itself.
 */
export function maySendSession(cookies: CookieNames, apiBase: string): boolean {
  const sameOrigin = !apiBase || (apiBase.startsWith('/') && !apiBase.startsWith('//'));
  if (!sameOrigin) return true;
  return SESSION_COOKIE_NAMES.some((name) => cookies.has(name));
}
