// The server renders a page by the session cookie: without one it sends the signed-out home page.
// The fixture answers the session read as signed in whatever a request carries, so a signed-in
// browser here must hold the cookie, and a spec of the signed-out pages takes it away.
import { SESSION_COOKIE_NAMES } from '../src/lib/auth/sessionCookie';

/** The cookie's name over plain HTTP. */
const PLAIN_HTTP_NAME = SESSION_COOKIE_NAMES.find((name) => !name.startsWith('__Host-'))!;

export function signedInState(baseURL: string) {
  return {
    cookies: [
      {
        name: PLAIN_HTTP_NAME,
        // Only its presence counts.
        value: 'browser-fixture-session',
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
