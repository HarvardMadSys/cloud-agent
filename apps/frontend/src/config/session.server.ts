import 'server-only';

import type { SessionUserApi } from '@/lib/api/session';
import { maySendSession, sessionCookieHeader, type CookieValues } from '@/lib/auth/sessionCookie';
import { parseSessionUser } from '@/lib/auth/sessionUser';
import { controlPlaneUrl, readInTime } from './controlPlane.server';

/** Who a page request comes from; null when the server cannot tell, and the browser asks. */
export type RequestSession = { signedIn: true; user: SessionUserApi } | { signedIn: false } | null;

/**
 * Asks the control plane whose session a page request carries, so that the first HTML can hold the
 * signed-in page.
 *
 * The answer belongs to that one request. It is never kept in this module, cached or logged, and
 * the control plane is sent the session cookie alone. An outage, a slow answer or a web server
 * without a control-plane address is null, never "signed out".
 */
export async function readRequestSession(
  cookies: CookieValues,
  apiBase: string,
): Promise<RequestSession> {
  if (!maySendSession(cookies, apiBase)) return { signedIn: false };
  const api = controlPlaneUrl();
  const cookie = sessionCookieHeader(cookies, apiBase);
  if (!api || !cookie) return null;
  return readInTime<{ signedIn: true; user: SessionUserApi } | { signedIn: false }>(
    async (signal) => {
      const response = await fetch(`${api}/v1/session/me`, {
        headers: { cookie },
        cache: 'no-store',
        // The cookie goes to the control plane and nowhere it might point.
        redirect: 'error',
        signal,
      });
      if (response.status === 401) return { signedIn: false };
      const user = response.ok ? parseSessionUser(await response.json()) : null;
      return user && { signedIn: true, user };
    },
  );
}
