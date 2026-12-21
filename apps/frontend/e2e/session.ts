// The session cookie a browser holds, as the browsers in these tests see it.
//
// A signed-in browser carries the control plane's session cookie with every
// request for a page (`src/lib/auth/sessionCookie.ts`), and the server renders
// the page by it: a request without one cannot be signed in, so it gets the
// signed-out home page in its HTML (#1678), which then reads what the
// deployment offers for sign-up. The fixture answers the session read as signed
// in whatever a request carries, so a browser here holds the cookie a real
// signed-in one would (`playwright.config.ts`), and a spec of the signed-out
// pages takes it away (`NO_SESSION`), as a first visit has none.
import { SESSION_COOKIE_NAMES } from '../src/lib/auth/sessionCookie';

/** The name the control plane gives the cookie over plain HTTP, as here. */
const PLAIN_HTTP_NAME = SESSION_COOKIE_NAMES.find((name) => !name.startsWith('__Host-'))!;

/** A browser that holds a session cookie, for the fixture's page address. */
export function signedInState(baseURL: string) {
  return {
    cookies: [
      {
        name: PLAIN_HTTP_NAME,
        // Only its presence counts: the fixture names no session by it.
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

/** A browser that holds no session cookie: a visitor who has not signed in. */
export const NO_SESSION = { cookies: [], origins: [] };
