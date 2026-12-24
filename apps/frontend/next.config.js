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

const SHELL = 'app/(agents)/layout';

/**
 * Sends what the shell around every page under `(agents)` is made of once, in a file of its own.
 * Next.js stops splitting a layout that is in many files already, and then sends a module the
 * layout shares with a page in both.
 */
function sendShellOnce(config) {
  const { splitChunks } = config.optimization;
  splitChunks.cacheGroups.shell = {
    name: 'shell',
    enforce: true,
    // Below React and the large libraries, which Next.js gives files of their own.
    priority: 20,
    chunks: (chunk) => Boolean(chunk.name?.startsWith('app/(agents)/')),
    test: (module, { chunkGraph }) => {
      const names = Array.from(chunkGraph.getModuleChunksIterable(module), ({ name }) => name);
      return names.includes(SHELL) && !names.includes('app/layout');
    },
  };
}

/** Has `next/dynamic` send preload links that the Content-Security-Policy allows. */
const PRELOAD_NONCE_RULE = {
  test: /[\\/]next[\\/]dist[\\/]shared[\\/]lib[\\/]lazy-dynamic[\\/]preload-chunks\.js$/,
  loader: require.resolve('./scripts/preload-nonce-loader.js'),
};

/** Files PDF.js asks for by name while it draws. Each stays a file; an import is its address. */
const PDF_DATA_RULE = {
  test: /[\\/]pdfjs-dist[\\/](cmaps|standard_fonts|wasm)[\\/][^\\/]+\.(bcmap|pfb|ttf|wasm)$/,
  type: 'asset/resource',
};

/**
 * `lib/api/agents.ts` only passes on what the files under it export. Without this, a page that
 * imports one name from it is sent all of them: New task had the terminals' connection.
 */
const AGENT_API_RULE = {
  test: /[\\/]src[\\/]lib[\\/]api[\\/]agents\.ts$/,
  sideEffects: false,
};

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
  webpack(config, { dev, isServer }) {
    if (!dev && !isServer) sendShellOnce(config);
    config.module.rules.push(AGENT_API_RULE);
    config.module.rules.push(PDF_DATA_RULE);
    // Only the server writes the links.
    if (isServer) config.module.rules.push(PRELOAD_NONCE_RULE);
    return config;
  },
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
