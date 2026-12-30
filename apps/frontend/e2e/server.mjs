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
import { parseBrowserTestPorts } from '../scripts/browser-test-ports.mjs';
import { freePorts } from '../scripts/free-ports.mjs';
import { startControlPlane, STUB_SESSION } from './controlPlane.mjs';
import { createFixture } from './service.mjs';

const env = {
  ...sanitizeRuntimeSiteEnvironment(process.env),
  NEXT_TELEMETRY_DISABLED: '1',
  NEXT_PUBLIC_AGENT_API_URL: '/api',
  AGENT_WEB_APP_NAME: 'Browser Regression Fixture',
  AGENT_CONTROL_PLANE_URL: '',
  // A deployment names its release; a page without one never asks for a newer one.
  AGENT_DEPLOYMENT_SHA: 'a'.repeat(40),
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
const [appPort, readingAppPort] = await freePorts(2, { besides: ports });
const app = await startStandalone({ env, port: appPort });
// The same build with a control plane to ask, so that it reads the session before it renders. It
// serves the browsers that hold one of that control plane's sessions (`e2e/session.ts`).
const controlPlane = await startControlPlane();
const readingApp = await startStandalone({
  env: { ...env, AGENT_CONTROL_PLANE_URL: controlPlane.url },
  port: readingAppPort,
});
// The proxies and fixtures end with this process, so only the apps have to be stopped first.
async function quit(error) {
  if (error) console.error(error);
  await Promise.allSettled([app.stop(), readingApp.stop()]);
  process.exit(1);
}
for (const { child } of [app, readingApp]) child.once('exit', () => void quit());
// The apps hold no test state, so the workers share them.
// A proxy never hangs up on a quiet test. After Node's 5 seconds it would, even on a request that
// already waits while the computer is busy, and that request fails with ECONNRESET.
const proxyTo = (fixture) =>
  createServer({ keepAliveTimeout: 0 }, async (req, res) => {
    try {
      if (await fixture.handle(req, res)) return;
      const upstream = proxyRequest(
        {
          hostname: '127.0.0.1',
          port: (STUB_SESSION.test(req.headers.cookie ?? '') ? readingApp : app).port,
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
try {
  await Promise.all(
    [app, readingApp].map((server) =>
      waitForResponse(`http://127.0.0.1:${server.port}/login`, {
        server,
        timeoutMs: 10_000,
        acceptResponse: (response) => response.ok,
      }),
    ),
  );
  // In order: the Playwright config waits for the last port to answer.
  for (const port of ports) {
    const proxy = proxyTo(createFixture());
    await new Promise((resolve, reject) => {
      proxy.once('error', reject);
      proxy.listen(port, '127.0.0.1', resolve);
    });
  }
} catch (error) {
  await quit(error);
}
