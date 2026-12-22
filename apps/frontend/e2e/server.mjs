// The production app behind a same-origin HTTP API fixture; no test route or auth bypass is
// compiled in. Browser offline mode therefore fails actual fetches, which page.route().fulfill()
// would bypass.
import { createServer, request as proxyRequest } from 'node:http';
import {
  buildStandalone,
  productionBuildEnvironment,
  sanitizeRuntimeSiteEnvironment,
  startStandalone,
  verifyStandaloneVariant,
  waitForResponse,
} from '../scripts/standalone-harness.mjs';
import { createE2EServerLifecycle, unexpectedExitCode } from '../scripts/e2e-server-lifecycle.mjs';
import { parseBrowserTestPorts } from '../scripts/browser-test-ports.mjs';
import { createFixture } from './service.mjs';

const env = {
  ...sanitizeRuntimeSiteEnvironment(process.env),
  NEXT_TELEMETRY_DISABLED: '1',
  NEXT_PUBLIC_AGENT_API_URL: '/api',
  AGENT_WEB_APP_NAME: 'Browser Regression Fixture',
  AGENT_CONTROL_PLANE_URL: '',
};
const variant = { name: 'web-root', apiUrl: '/api' };
// Built as the runtime site config check builds it, so the suite can test either's artifact. The
// fixture's identity above is for the running server only.
if (process.env.CLOUD_AGENT_E2E_SKIP_BUILD !== '1') {
  buildStandalone(variant, { env: productionBuildEnvironment() });
}
verifyStandaloneVariant(variant);
// `--build-only` stops here, with the app built: CI builds it while it
// installs the browser, then runs the suite with CLOUD_AGENT_E2E_SKIP_BUILD=1.
if (process.argv.includes('--build-only')) process.exit(0);
// One port per Playwright worker, each with an API fixture of its own.
const ports = parseBrowserTestPorts(process.env.CLOUD_AGENT_E2E_PORTS);
const app = await startStandalone({ env });
const lifecycle = createE2EServerLifecycle({
  app,
  onUnexpectedAppExit(code, error) {
    if (error) console.error(error);
    process.exitCode = unexpectedExitCode(code);
  },
});
try {
  await waitForResponse(`http://127.0.0.1:${app.port}/login`, {
    server: app,
    timeoutMs: 10_000,
    acceptResponse: (response) => response.ok,
  });
} catch (error) {
  await lifecycle.stop();
  throw error;
}
// The app holds no test state, so the workers share it.
const proxyTo = (fixture) =>
  createServer(async (req, res) => {
    try {
      if (await fixture.handle(req, res)) return;
      const upstream = proxyRequest(
        {
          hostname: '127.0.0.1',
          port: app.port,
          path: req.url,
          method: req.method,
          headers: req.headers,
        },
        (reply) => {
          res.writeHead(reply.statusCode, reply.headers);
          reply.pipe(res);
        },
      );
      upstream.on('error', () => {
        if (!res.headersSent) res.writeHead(502);
        res.end('Browser-test app unavailable');
      });
      req.pipe(upstream);
    } catch (error) {
      console.error(error);
      res.writeHead(500).end('Fixture error');
    }
  });
await lifecycle.listen({
  servers: ports.map((port) => {
    const fixture = createFixture();
    return { proxy: proxyTo(fixture), fixture, port };
  }),
});
