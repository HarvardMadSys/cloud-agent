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
  async headers() {
    return [{ source: '/:path*', headers: SECURITY_HEADERS }];
  },
};

module.exports = nextConfig;
