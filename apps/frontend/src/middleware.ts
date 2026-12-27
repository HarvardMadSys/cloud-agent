import { NextResponse, type NextRequest } from 'next/server';

import {
  bootScriptHash,
  contentSecurityPolicy,
  createNonce,
  EXTENSION_HOST_PATH,
  extensionHostPolicy,
  formActionFor,
  isVsCode,
} from '@/config/contentSecurityPolicy';

async function policyFor(pathname: string): Promise<string> {
  if (pathname === EXTENSION_HOST_PATH) return extensionHostPolicy();
  return contentSecurityPolicy({
    nonce: createNonce(),
    bootScriptHash: await bootScriptHash(),
    development: process.env.NODE_ENV === 'development',
    vsCode: isVsCode(pathname),
    formTargets: formActionFor(pathname),
  });
}

/**
 * Give each document its Content-Security-Policy and script nonce.
 *
 * The policy is set on the request as well as on the response. Next reads the
 * nonce from the request's `Content-Security-Policy` header while it renders
 * and sets it on every script it emits; the response header is the one the
 * browser enforces. Overwriting the request header also means a value a client
 * sent cannot choose the nonce. `contentSecurityPolicy.ts` explains the policy.
 */
export async function middleware(request: NextRequest) {
  const policy = await policyFor(request.nextUrl.pathname);
  const headers = new Headers(request.headers);
  headers.set('content-security-policy', policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set('content-security-policy', policy);
  return response;
}

export const config = {
  // Documents and RSC payloads; not the hashed build assets, which run no
  // policy of their own and would only pay for a nonce. The home page `/` is
  // listed on its own; `scripts/check-runtime-site-config.mjs` checks it.
  //
  // Only the assets themselves are skipped: the files under `_next/static/`,
  // where Next answers a missing one with plain text, and the image optimizer
  // at exactly `_next/image`. A bare prefix would also skip pages beside them,
  // and the app's icons are `/icon.svg`, `/icon1.png` and `/apple-icon.png`,
  // none at `/favicon.ico`, so it renders `/favicon.ico` or
  // `/_next/static-x` as a page, which would then have no policy at all.
  // `middleware.test.ts` checks the paths with Next's own matcher.
  matcher: ['/', '/((?!_next/static/|_next/image$).*)'],
};
