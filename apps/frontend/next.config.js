/** @type {import('next').NextConfig} */

// The browser addresses the control plane directly: same-origin under `/api`, the only relative
// prefix the edge routes, or an absolute cross-origin URL.
const rawApiPrefix = (process.env.NEXT_PUBLIC_AGENT_API_URL || '').trim().replace(/\/+$/, '');
if (rawApiPrefix.startsWith('/') && rawApiPrefix !== '/api') {
  throw new Error(
    `NEXT_PUBLIC_AGENT_API_URL is ${JSON.stringify(rawApiPrefix)}; a relative browser API ` +
      'prefix must be "/api", where the edge routes the control plane. Use an absolute URL ' +
      'for a cross-origin deployment.',
  );
}

// The Content-Security-Policy carries a per-request nonce, so `src/middleware.ts` sets it.
// Strict-Transport-Security belongs to whatever terminates TLS
// (`deploy/control-plane/edge.nginx.conf`).
const SECURITY_HEADERS = [
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  // Cross-origin requests learn the origin only, never a conversation's path.
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'X-Frame-Options', value: 'DENY' },
];

// `next build` lints the app and checks its types before it compiles it. CI
// runs both as checks of their own: `npm run lint`, and `npm run type-check`,
// which generates the route types the build would check (`next typegen`). So
// the builds CI makes set CLOUD_AGENT_BUILD_SKIP_CHECKS=1 and skip them, and a
// release image or a local `npm run build` keeps them.
const skipBuildChecks = process.env.CLOUD_AGENT_BUILD_SKIP_CHECKS === '1';

const nextConfig = {
  reactStrictMode: true,
  output: 'standalone',
  poweredByHeader: false,
  // How long, in seconds, the browser's router shows an opened page again without asking the server
  // for it. The default, 0, held a click on New task until the payload of a page that was open a
  // moment before had come again. 300 is what Next.js gives a page it prefetched in full.
  //
  // It is safe because those payloads name components and no data: the pages under `(agents)` read
  // everything in the browser, from the control plane, as the signed-in account. The two routes
  // that read on the server answer for it themselves (`src/app/serverReads.test.ts` lists them).
  experimental: { staleTimes: { dynamic: 300 } },
  eslint: { ignoreDuringBuilds: skipBuildChecks },
  typescript: { ignoreBuildErrors: skipBuildChecks },
  async headers() {
    return [{ source: '/:path*', headers: SECURITY_HEADERS }];
  },
  // Where the Usage page was. Not a page that calls `redirect()`: that one moves the reader in the
  // browser, and a section the link names is then not scrolled to. Temporary, so that no browser
  // keeps it for good.
  async redirects() {
    return [{ source: '/settings/usage', destination: '/usage', permanent: false }];
  },
};

module.exports = nextConfig;
