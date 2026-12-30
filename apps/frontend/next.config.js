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

// VS Code takes more than half of a build's time. CI builds a pull request without it when the
// change is to none of its files (`scripts/ci_affected.py`). Where the editor would open, such a
// build says that the page could not be displayed.
const withoutVsCode = process.env.CLOUD_AGENT_BUILD_WITHOUT_VSCODE === '1';

const ROOT = 'app/layout';
const SHELL = 'app/(agents)/layout';
const ADMIN = 'app/(agents)/admin/layout';

/**
 * Sends what a layout is made of once, in a file of its own that every page in it loads. Next.js
 * stops splitting a layout that is in many files already, and then sends a module the layout
 * shares with a page in both. What `without` names keeps its modules: the layouts around this one
 * have files of their own.
 */
function sendLayoutOnce(config, name, layout, without) {
  config.optimization.splitChunks.cacheGroups[name] = {
    name,
    enforce: true,
    // Below React and the large libraries, which Next.js gives files of their own.
    priority: 20,
    chunks: (chunk) => Boolean(chunk.name?.startsWith(layout.slice(0, -'layout'.length))),
    test: (module, { chunkGraph }) => {
      const names = Array.from(chunkGraph.getModuleChunksIterable(module), ({ name }) => name);
      return names.includes(layout) && !without.some((other) => names.includes(other));
    },
  };
}

function sendLayoutsOnce(config) {
  // The screen for a layout that failed shows when this file does not load, so what both need
  // stays out of it.
  sendLayoutOnce(config, 'root', ROOT, ['app/global-error']);
  sendLayoutOnce(config, 'shell', SHELL, [ROOT]);
  sendLayoutOnce(config, 'admin', ADMIN, [ROOT, SHELL]);
}

/**
 * Sends VS Code as one file. Next.js makes some twenty of it, and the script that every page loads
 * first lists each file by its name. The page's own runtime, because a worker has its own copy.
 */
function sendVsCodeAsOne(config) {
  config.optimization.splitChunks.cacheGroups.vscode = {
    name: 'vscode',
    enforce: true,
    // Above the large libraries, which Next.js gives files of their own.
    priority: 50,
    chunks: (chunk) => !chunk.canBeInitial() && chunk.runtime === 'webpack',
    test: /[\\/]@codingame[\\/]/,
  };
}

/** Keeps the worker that extensions run in whole: its frame has no address to load a part from. */
function sendExtensionHostWhole(config) {
  const { splitChunks } = config.optimization;
  const { chunks } = splitChunks;
  splitChunks.chunks = (chunk) => chunk.name !== 'extension-host' && chunks(chunk);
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

/**
 * The Markdown library's table of what SVG's attributes are called, which it reads for an `<svg>`
 * that a plugin put into the text. No plugin here does, and raw HTML shows as text.
 * Unit tests run with the whole table, so none would show that a new plugin needs it.
 */
const SVG_NAMES_RULE = {
  test: /[\\/]property-information[\\/]lib[\\/]svg\.js$/,
  loader: require.resolve('./scripts/no-svg-names-loader.js'),
};

/**
 * Two of VS Code's libraries name modules of Node.js that a browser never asks them for: one to
 * read its WebAssembly from a disk, one to draw a terminal font's ligatures, which are off.
 */
function leaveOutNodeParts(config, webpack) {
  config.resolve.alias['@xterm/addon-ligatures'] = false;
  config.plugins.push(
    new webpack.IgnorePlugin({
      resourceRegExp: /^node:fs\/promises$/,
      contextRegExp: /[\\/]@vscode[\\/]diff[\\/]/,
    }),
  );
}

/**
 * VS Code's pages for its web views and for the frame its extensions run in. They would be served
 * from the app's own origin with no Content-Security-Policy, so none of these files is written to
 * the build. The frame has a route (`app/vscode-extension-host`), and web views do not open.
 */
const VSCODE_LEFT_OUT =
  /[\\/]@codingame[\\/].*([\\/]resources[\\/].*\.(js|map)|\.html|[\\/]service-worker\.js)$/;

const VSCODE_LEFT_OUT_RULE = {
  test: VSCODE_LEFT_OUT,
  resourceQuery: { not: /^\?source$/ },
  type: 'asset/resource',
  generator: { emit: false },
};

const VSCODE_NETWORK_RULE = {
  test: /[\\/]@codingame[\\/].*\.js$/,
  exclude: [
    VSCODE_LEFT_OUT,
    // The worker that extensions run in, whose frame limits its network.
    /[\\/]workbench[\\/]api[\\/](common|worker)[\\/]/,
  ],
  loader: require.resolve('./scripts/vscode-network-loader.js'),
};

const VSCODE_WORKER_RULE = {
  test: /[\\/]@codingame[\\/].*[\\/]workbench[\\/]api[\\/]worker[\\/]extensionHostWorker\.js$/,
  loader: require.resolve('./scripts/vscode-worker-loader.js'),
};

/**
 * Keeps VS Code out of both server compiles, for Node.js and for the edge. It runs in the browser
 * alone (`ssr: false`), and was more than half of the modules compiled for the server. A module
 * that needs it throws if a server ever loads it. The page of the extensions' frame is asked for
 * by a name of its own (`serveExtensionHost`), so the route that serves it still gets it.
 */
function leaveOutVsCode(config, webpack) {
  config.plugins.push(new webpack.IgnorePlugin({ resourceRegExp: /^@codingame\// }));
}

/** The page of the frame that extensions run in, as the route that serves it reads it. */
const EXTENSION_HOST_PAGE = require
  .resolve('@codingame/monaco-vscode-extensions-service-override')
  .replace(
    /index\.js$/,
    'vscode/src/vs/workbench/services/extensions/worker/webWorkerExtensionHostIframe.html',
  );

function serveExtensionHost(config) {
  config.resolve.alias['vscode-extension-host.html$'] = `${EXTENSION_HOST_PAGE}?source`;
  config.module.rules.push(
    { resourceQuery: /^\?source$/, type: 'asset/source' },
    {
      test: /[\\/]agents[\\/]vscode[\\/]extensions\.ts$/,
      parser: { worker: ['WorkerUrl from ./workerUrl'] },
    },
  );
}

/** The tabs Admin → Settings had before its subjects had addresses, and where each is now. */
const SETTINGS_TABS = {
  general: 'general',
  accounts: 'sign-in',
  content: 'tasks',
  operations: 'tasks',
  'models-category': 'models',
  integrations: 'integrations',
  compute: 'servers',
  sandbox: 'sandboxes',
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
  webpack(config, { dev, isServer, webpack }) {
    leaveOutNodeParts(config, webpack);
    if (isServer || withoutVsCode) leaveOutVsCode(config, webpack);
    if (!dev && !isServer) {
      sendLayoutsOnce(config);
      sendVsCodeAsOne(config);
      sendExtensionHostWhole(config);
      // Next.js names a file that some page loads first with a `-`, and any other with a `.`. The
      // list of the files that load later is on every page, and had a line for each of the first.
      config.output.chunkFilename = config.output.filename;
    }
    config.module.rules.push(AGENT_API_RULE);
    config.module.rules.push(SVG_NAMES_RULE);
    config.module.rules.push(PDF_DATA_RULE);
    config.module.rules.push(VSCODE_LEFT_OUT_RULE);
    config.module.rules.push(VSCODE_NETWORK_RULE);
    config.module.rules.push(VSCODE_WORKER_RULE);
    serveExtensionHost(config);
    // Only the server writes the links.
    if (isServer) config.module.rules.push(PRELOAD_NONCE_RULE);
    return config;
  },
  async headers() {
    return [{ source: '/:path*', headers: SECURITY_HEADERS }];
  },
  // Where the Usage page, the mail to accounts and Activity's lists were. Not a page that calls
  // `redirect()`: that one moves the reader in the browser, and a section the link names is then
  // not scrolled to. Temporary, so that no browser keeps it for good. The query goes along.
  async redirects() {
    return [
      { source: '/settings/usage', destination: '/usage', permanent: false },
      {
        source: '/admin/users/mail',
        destination: '/admin/users/announcements',
        permanent: false,
      },
      { source: '/admin/sessions', destination: '/admin/activity', permanent: false },
      { source: '/admin/conversations', destination: '/admin/activity', permanent: false },
      {
        source: '/admin/activity',
        has: [{ type: 'query', key: 'level', value: 'sandboxes' }],
        destination: '/admin/sandboxes',
        permanent: false,
      },
      // A tab of the settings until it got a page.
      {
        source: '/admin/settings',
        has: [{ type: 'query', key: 'tab', value: 'versions' }],
        destination: '/admin/agents',
        permanent: false,
      },
      {
        source: '/admin/settings',
        has: [{ type: 'query', key: 'tab', value: 'models' }],
        destination: '/admin/models',
        permanent: false,
      },
      {
        source: '/admin/settings',
        has: [{ type: 'query', key: 'tab', value: 'admin-tokens' }],
        destination: '/admin/security#admin-tokens',
        permanent: false,
      },
      // The form for an account has a page of its own.
      {
        source: '/admin/settings',
        has: [
          { type: 'query', key: 'tab', value: 'compute' },
          { type: 'query', key: 'add' },
        ],
        destination: '/admin/settings/servers/cloud-accounts',
        permanent: false,
      },
      ...Object.entries(SETTINGS_TABS).map(([tab, subject]) => ({
        source: '/admin/settings',
        has: [{ type: 'query', key: 'tab', value: tab }],
        destination: `/admin/settings/${subject}`,
        permanent: false,
      })),
    ];
  },
};

module.exports = nextConfig;
