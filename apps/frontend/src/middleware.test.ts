// Which requests the middleware runs on, and so which responses carry the
// Content-Security-Policy and script nonce it sets. The policy itself is
// tested in `config/contentSecurityPolicy.test.ts`.
//
// Asked of Next's own matcher: `unstable_doesMiddlewareMatch` compiles
// `config.matcher` as the build does, with the `_next/data` prefix, transport
// suffixes and trailing slash Next adds, and with a mounted variant's base
// path in front. Whether a served build sends the policy on these pages is
// checked by `scripts/check-runtime-site-config.mjs`.

import { unstable_doesMiddlewareMatch } from 'next/experimental/testing/server';
import { describe, expect, it } from 'vitest';

import { config } from './middleware';

function runsOn(path: string, basePath: string): boolean {
  return unstable_doesMiddlewareMatch({
    config,
    url: `http://localhost${path === '/' ? basePath || '/' : `${basePath}${path}`}`,
    nextConfig: { basePath },
  });
}

describe.each(['', '/agents'])('the middleware under the base path %j', (basePath) => {
  it('runs on every page', () => {
    for (const path of [
      '/',
      '/login',
      '/settings/models',
      '/settings/models?connected=1',
      // Paths beside the build's assets. The app ships no `/favicon.ico` (its
      // icons are `icon.svg`, `icon1.png` and `apple-icon.png`), so these render
      // a conversation's page or the not-found page, documents like any other.
      '/favicon.ico',
      '/favicon.icon',
      '/faviconXico',
      '/_next/static',
      '/_next/static-x',
      '/_next/imagex',
      '/_next/image-x/y',
    ]) {
      expect.soft(runsOn(path, basePath), path).toBe(true);
    }
  });

  it('skips the build’s assets', () => {
    for (const path of [
      '/_next/static/chunks/a.js',
      '/_next/static/css/a.css',
      '/_next/image',
      '/_next/image?url=%2Fa.png&w=64&q=75',
    ]) {
      expect.soft(runsOn(path, basePath), path).toBe(false);
    }
  });
});
