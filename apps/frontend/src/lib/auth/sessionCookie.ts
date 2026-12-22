// The browser's session is one HttpOnly cookie (`cloud_agent/accounts/session_cookie.py`), named
// `__Host-…` wherever it is Secure. That a page request carries one does not say that it is signed
// in: the session may have ended. Only the control plane can tell (`config/session.server.ts`).
//
// `tests/unit/test_frontend_session_cookie.py` keeps these names equal to the control plane's.

export const SESSION_COOKIE_NAMES = [
  '__Host-cloud_agent_local_session',
  'cloud_agent_local_session',
] as const;

export interface CookieNames {
  has(name: string): boolean;
}

export interface CookieValues extends CookieNames {
  get(name: string): { value: string } | undefined;
}

/** Whether the browser API is on the page's own origin (`apiBase` empty or relative). */
function sameOrigin(apiBase: string): boolean {
  return !apiBase || (apiBase.startsWith('/') && !apiBase.startsWith('//'));
}

/**
 * Whether the request for a page may carry a session. False only when the browser API is on the
 * page's own origin and the request carries neither name: an API on another origin keeps its cookie
 * to itself.
 */
export function maySendSession(cookies: CookieNames, apiBase: string): boolean {
  if (!sameOrigin(apiBase)) return true;
  return SESSION_COOKIE_NAMES.some((name) => cookies.has(name));
}

/** The characters a session token is made of: none can end the value or start another cookie. */
const TOKEN = /^[\w.~-]+$/;

/**
 * The `Cookie` header that presents a page request's session to the control plane: the session
 * cookies as they came and no other. Null when there is none to present, or one this server should
 * not pass on: an API on another origin has its own.
 */
export function sessionCookieHeader(cookies: CookieValues, apiBase: string): string | null {
  if (!sameOrigin(apiBase)) return null;
  const pairs: string[] = [];
  for (const name of SESSION_COOKIE_NAMES) {
    const value = cookies.get(name)?.value;
    if (value === undefined) continue;
    if (!TOKEN.test(value)) return null;
    pairs.push(`${name}=${value}`);
  }
  return pairs.length ? pairs.join('; ') : null;
}
