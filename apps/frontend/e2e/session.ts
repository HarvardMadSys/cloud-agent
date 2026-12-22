// The server renders a page by the session cookie: without one it sends the signed-out home page.
// The fixture answers the session read as signed in whatever a request carries, so a signed-in
// browser here must hold the cookie, and a spec of the signed-out pages takes it away.
import { SESSION_COOKIE_NAMES } from '../src/lib/auth/sessionCookie';

/** The cookie's name over plain HTTP. */
const PLAIN_HTTP_NAME = SESSION_COOKIE_NAMES.find((name) => !name.startsWith('__Host-'))!;

/**
 * `session` names what the control plane says of it (`controlPlane.mjs`): `as-<account>`, `ended`
 * or `unanswered`. By default the app has no control plane to ask, and the browser reads the
 * session.
 */
export function signedInState(baseURL: string, session = 'browser-fixture-session') {
  return {
    cookies: [
      {
        name: PLAIN_HTTP_NAME,
        value: session,
        domain: new URL(baseURL).hostname,
        path: '/',
        expires: -1,
        httpOnly: true,
        secure: false,
        sameSite: 'Lax' as const,
      },
    ],
    origins: [],
  };
}

export const NO_SESSION = { cookies: [], origins: [] };
