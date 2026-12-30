#!/usr/bin/env node
// Build the web artifact once, serve it under different runtime environments, and read what it
// renders: a value resolved during `next build` and frozen into the bundle is only visible here.
//
// Run from `apps/frontend/`. With --saved-config-only, only request-scoped caching is checked,
// against an existing build.

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { join } from 'node:path';
import {
  buildStandalone,
  productionBuildEnvironment,
  sanitizeRuntimeSiteEnvironment,
  STATIC_DIR,
  startStandalone,
  waitForResponse,
} from './standalone-harness.mjs';

const SENTINEL = 'sentinel-runtime-config-must-not-leak';
const STARTUP_TIMEOUT_MS = 60_000;
const POLL_INTERVAL_MS = 400;

/** A check that did not hold: its message says all. Any other error is printed with its stack. */
class FailedCheck extends Error {}

function fail(message) {
  console.error(`::error title=Runtime site config::${message}`);
  throw new FailedCheck(message);
}

const CATALOG = JSON.parse(
  readFileSync(new URL('../../../deploy/release/artifact_catalog.json', import.meta.url), 'utf8'),
);
const { name: WEB, api_url: apiUrl } = CATALOG.artifacts.find(({ role }) => role === 'web');

function deployment(spec) {
  return {
    ...spec,
    env: {
      AGENT_WEB_APP_NAME: spec.appName,
      AGENT_WEB_ORG_NAME: spec.orgName,
      AGENT_WEB_ORG_URL: spec.orgUrl,
      AGENT_WEB_STATUS_URL: spec.statusUrl,
      AGENT_WEB_DOCS_URL: spec.docsUrl,
      AGENT_WEB_CONTACT_URL: spec.contactUrl,
      AGENT_DEPLOYMENT_SHA: spec.version,
      AGENT_WEB_DEPLOYED_AT: spec.deployedAt,
      // Proves that an unrelated value cannot ride along with the allowlisted ones.
      AGENT_SESSION_SECRET: SENTINEL,
    },
  };
}

const DEPLOYMENTS = [
  deployment({
    name: 'alpha',
    version: 'a'.repeat(40),
    deployedAt: '2026-08-07T12:00:00.000Z',
    appName: 'Alpha Agents',
    orgName: 'Alpha Research',
    orgUrl: 'https://alpha.example',
    statusUrl: 'https://status.alpha.example/',
    docsUrl: 'https://docs.alpha.example/agents/',
    contactUrl: 'mailto:help@alpha.example',
  }),
  deployment({
    name: 'beta',
    version: 'b'.repeat(40),
    deployedAt: '2026-08-08T18:00:00.000Z',
    appName: 'Beta Agents',
    orgName: 'Beta Research',
    orgUrl: 'https://beta.example',
    statusUrl: 'https://status.beta.example/',
    docsUrl: 'https://docs.beta.example/',
    contactUrl: 'https://support.beta.example/',
  }),
];

// A copy of `NEUTRAL_SITE_CONFIG` in src/config/neutralSite.ts, which this script cannot import.
const NEUTRAL = {
  appName: 'Cloud Agent',
  orgName: '',
  orgUrl: '',
  statusUrl: '',
  docsUrl: '',
  contactUrl: '',
};

function titleOf(html) {
  return firstMatch(html, /<title[^>]*>([^<]*)<\/title>/i);
}

function firstMatch(html, pattern) {
  const match = html.match(pattern);
  return match ? match[1].trim() : null;
}

function textOf(html, tag) {
  const inner = firstMatch(html, new RegExp(`<${tag}[^>]*>([\\s\\S]*?)</${tag}>`, 'i'));
  return inner === null ? null : inner.replace(/<[^>]*>/g, '').trim();
}

function identityValues(target) {
  return [
    ['app name', target.appName],
    ['organisation', target.orgName],
    ['organisation URL', target.orgUrl],
    ['status URL', target.statusUrl],
    ['documentation URL', target.docsUrl],
    ['contact URL', target.contactUrl],
  ];
}

/** The RSC payload that the client hydrates from, which Next inlines as `self.__next_f.push`. */
function flightPayload(html) {
  const chunks = [...html.matchAll(/self\.__next_f\.push\(\[\d+,\s*"((?:[^"\\]|\\.)*)"\]\)/g)];
  if (chunks.length === 0) {
    fail('the document carries no RSC payload, so the hydration assertions would pass vacuously');
  }
  return chunks.map((chunk) => JSON.parse(`"${chunk[1]}"`)).join('');
}

function serializedIdentity(payload) {
  const match = payload.match(/"branding":\{[^{}]*\}/);
  if (!match) {
    fail(
      'the RSC payload carries no serialized identity, so the client has nothing to hydrate from',
    );
  }
  return JSON.parse(match[0].slice('"branding":'.length));
}

function expectedIdentity(target) {
  return {
    appName: target.appName,
    orgName: target.orgName,
    // Through `URL`, the way the parser keeps them: `https://alpha.example/`.
    orgUrl: new URL(target.orgUrl).toString(),
    statusUrl: new URL(target.statusUrl).toString(),
    docsUrl: new URL(target.docsUrl).toString(),
    contactUrl: new URL(target.contactUrl).toString(),
  };
}

function clientBundle() {
  const chunks = [];
  const walk = (dir) => {
    for (const entry of readdirSync(dir)) {
      const path = join(dir, entry);
      if (statSync(path).isDirectory()) walk(path);
      else if (entry.endsWith('.js')) chunks.push(readFileSync(path, 'utf8'));
    }
  };
  if (existsSync(STATIC_DIR)) walk(STATIC_DIR);
  return chunks.join('\n');
}

async function startServer(env) {
  return startStandalone({
    env: {
      ...sanitizeRuntimeSiteEnvironment(process.env),
      ...env,
    },
    captureOutput: true,
  });
}

async function render(env, path = '/login') {
  const server = await startServer(env);
  try {
    const response = await waitForResponse(`http://127.0.0.1:${server.port}${path}`, {
      server,
      timeoutMs: STARTUP_TIMEOUT_MS,
      pollIntervalMs: POLL_INTERVAL_MS,
    });
    return { status: response.status, html: await response.text(), logs: server.logs.join('') };
  } finally {
    await server.stop();
  }
}

/** The identity that the payload serializes and the head and body show, all of `expected`. */
function assertIdentity(where, rendered, expected) {
  if (rendered.status !== 200) {
    fail(`${where}: GET /login answered ${rendered.status}\n${rendered.logs}`);
  }
  const title = titleOf(rendered.html);
  if (title !== expected.appName) {
    fail(
      `${where}: <title> is ${JSON.stringify(title)}, expected ${JSON.stringify(expected.appName)}`,
    );
  }
  const heading = textOf(rendered.html, 'h1');
  if (heading !== expected.appName) {
    fail(
      `${where}: the rendered <h1> is ${JSON.stringify(heading)}, expected ${JSON.stringify(expected.appName)}`,
    );
  }
  const payload = flightPayload(rendered.html);
  const identity = serializedIdentity(payload);
  if (JSON.stringify(identity) !== JSON.stringify(expected)) {
    fail(
      `${where}: the RSC payload serializes ${JSON.stringify(identity)}, expected ${JSON.stringify(expected)}`,
    );
  }
  for (const [subject, text] of [
    ['the document', rendered.html],
    ['the RSC payload', payload],
  ]) {
    if (text.includes(SENTINEL)) {
      fail(`${where}: a variable that is not on the allowlist reached ${subject}`);
    }
    for (const other of DEPLOYMENTS) {
      if (other.appName === expected.appName) continue;
      for (const [field, value] of identityValues(other)) {
        if (text.includes(value)) {
          fail(`${where}: ${subject} contains the ${other.name} ${field} ${JSON.stringify(value)}`);
        }
      }
    }
  }
}

function assertRendered(target, rendered) {
  const where = target.name;
  const { html } = rendered;
  assertIdentity(where, rendered, expectedIdentity(target));

  // The footer dates a deployment in US Eastern time; en-CA writes that date as YYYY-MM-DD.
  const deployedDate = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/New_York',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(target.deployedAt));
  const footer = textOf(html, 'footer');
  if (
    !footer.includes(target.version.slice(0, 7)) ||
    !footer.includes(`${deployedDate} · `) ||
    !html.includes(`dateTime="${target.deployedAt}"`)
  ) {
    fail(`${where}: the footer does not show this deployment's version and date`);
  }

  const asset = firstMatch(html, /(?:src|href)="([^"]*\/_next\/static\/[^"]*)"/);
  if (!asset?.startsWith('/_next/static/')) {
    fail(`${where}: an asset URL is ${JSON.stringify(asset)}, not under /_next/static/`);
  }

  for (const [field, value] of identityValues(target)) {
    if (!html.includes(value)) {
      fail(`${where}: the ${field} ${JSON.stringify(value)} is not in the document`);
    }
  }
}

function assertBundleIsClean() {
  const bundle = clientBundle();
  if (bundle.includes(SENTINEL)) {
    fail('a variable that is not on the allowlist reached the client bundle');
  }
  for (const target of DEPLOYMENTS) {
    for (const [field, value] of identityValues(target)) {
      if (bundle.includes(value)) {
        fail(
          `the ${target.name} ${field} ${JSON.stringify(value)} is baked into the client bundle`,
        );
      }
    }
  }
}

/** Metadata and layout share one settings read per request; a stalled one cannot delay the page. */
async function assertSavedConfigRequestScope() {
  let target = DEPLOYMENTS[0];
  let reads = 0;
  let mode = 'slow headers';
  const fallbackTimings = [];
  const controlPlane = createServer((request, response) => {
    if (request.url !== '/v1/agent/site-config') {
      response.writeHead(404).end();
      return;
    }
    reads += 1;
    const saved = {
      branding: expectedIdentity(target),
    };
    if (mode === 'http') {
      response.writeHead(503).end();
      return;
    }
    if (mode === 'invalid') {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ branding: { ...saved.branding, docsUrl: 'javascript:1' } }));
      return;
    }
    if (mode === 'slow body') {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.write(JSON.stringify(saved).slice(0, 1));
    }
    // Slow enough that the two readers, metadata and layout, overlap.
    const slowBody = mode === 'slow body';
    const timer = setTimeout(
      () => {
        if (slowBody) response.end(JSON.stringify(saved).slice(1));
        else {
          response.writeHead(200, { 'content-type': 'application/json' });
          response.end(JSON.stringify(saved));
        }
      },
      mode.startsWith('slow') ? 5_000 : 20,
    );
    response.on('close', () => clearTimeout(timer));
  });
  await new Promise((done) => controlPlane.listen(0, '127.0.0.1', done));
  const server = await startServer({
    ...DEPLOYMENTS[0].env,
    AGENT_CONTROL_PLANE_URL: `http://127.0.0.1:${controlPlane.address().port}`,
  });
  const url = `http://127.0.0.1:${server.port}/login`;

  async function assertSnapshot(expected, label, bounded = false) {
    const before = reads;
    const started = performance.now();
    const response = await fetch(url, { signal: AbortSignal.timeout(2_500) });
    const html = await response.text();
    const elapsed = performance.now() - started;
    if (response.status !== 200) {
      throw new Error(`${label}: page answered ${response.status}\n${server.logs.join('')}`);
    }
    if (reads - before !== 1) {
      throw new Error(`${label}: rendered one page with ${reads - before} settings fetches`);
    }
    if (titleOf(html) !== expected.appName || textOf(html, 'h1') !== expected.appName) {
      throw new Error(`${label}: metadata and layout did not read the expected saved name`);
    }
    const identity = serializedIdentity(flightPayload(html));
    if (JSON.stringify(identity) !== JSON.stringify(expected)) {
      throw new Error(`${label}: hydration did not receive the expected saved identity`);
    }
    // The unit-tested 400ms read budget, with room for rendering on a busy CI host.
    if (bounded) {
      fallbackTimings.push(elapsed);
      if (elapsed > 1_500) {
        throw new Error(`${label}: fallback page took ${elapsed.toFixed(0)}ms (limit 1500ms)`);
      }
    }
  }

  try {
    // An asset request, so that startup neither hides the read budget nor primes the fallback.
    const chunk = readdirSync(join(STATIC_DIR, 'chunks')).find((file) =>
      /^main-app-.*\.js$/.test(file),
    );
    if (!chunk) throw new Error('No main-app chunk to check production server readiness');
    const asset = await waitForResponse(
      `http://127.0.0.1:${server.port}/_next/static/chunks/${chunk}`,
      { server },
    );
    await asset.arrayBuffer();
    if (asset.status !== 200 || reads !== 0) {
      throw new Error('static readiness request unexpectedly read settings');
    }

    for (const stalled of ['slow headers', 'slow body']) {
      mode = stalled;
      await assertSnapshot(NEUTRAL, `cold ${mode}`, true);
    }

    mode = 'success';
    for (const deployment of DEPLOYMENTS) {
      target = deployment;
      await assertSnapshot(expectedIdentity(target), `saved ${target.name}`);
    }

    for (const failure of ['slow headers', 'slow body', 'http', 'invalid']) {
      mode = failure;
      await assertSnapshot(expectedIdentity(target), `retained appearance after ${mode}`, true);
    }

    mode = 'success';
    target = DEPLOYMENTS[0];
    await assertSnapshot(expectedIdentity(target), 'saved edits after backend recovery');

    const before = reads;
    const responses = await Promise.all([fetch(url), fetch(url)]);
    await Promise.all(responses.map((response) => response.text()));
    if (responses.some((response) => response.status !== 200) || reads - before !== 2) {
      throw new Error('concurrent pages did not each read one settings snapshot');
    }
    console.log(
      'cold and retained appearance fallbacks rendered within ' +
        `${Math.max(...fallbackTimings).toFixed(0)}ms.`,
    );
  } finally {
    await server.stop();
    controlPlane.close();
  }
}

const STATIC_SECURITY_HEADERS = [
  ['x-content-type-options', 'nosniff'],
  ['referrer-policy', 'strict-origin-when-cross-origin'],
  ['x-frame-options', 'DENY'],
];

function assertStaticSecurityHeaders(where, headers) {
  for (const [name, value] of STATIC_SECURITY_HEADERS) {
    if (headers.get(name) !== value) {
      fail(`${where}: ${name} is ${JSON.stringify(headers.get(name))}, expected ${value}`);
    }
  }
  if (headers.has('x-powered-by')) fail(`${where}: the response still sends X-Powered-By`);
}

/**
 * Each script in a document must be allowed by its policy, by nonce or by hash. The mount point and
 * the paths beside the build's assets are ones that a matcher which skips the assets by prefix, or
 * is relative to `basePath`, would miss.
 */
async function assertSecurityHeaders() {
  const server = await startServer(DEPLOYMENTS[0].env);
  const origin = `http://127.0.0.1:${server.port}`;
  try {
    const nonces = new Set();
    let asset = null;
    const documents = [
      ['/', 200],
      ['/login', 200],
      ['/favicon.ico', 200],
      ['/_next/static-x', 404],
      ['/_next/imagex', 404],
    ];
    for (const [path, status] of documents) {
      const where = `security headers of ${path}`;
      const response = await waitForResponse(`${origin}${path}`, { server });
      const html = await response.text();
      if (response.status !== status) {
        fail(`${where}: answered ${response.status}, not ${status}\n${server.logs.join('')}`);
      }
      assertStaticSecurityHeaders(where, response.headers);

      const policy = response.headers.get('content-security-policy');
      if (!policy) fail(`${where}: the document has no Content-Security-Policy`);
      const directives = new Map(
        policy.split(';').map((directive) => {
          const [name, ...sources] = directive.trim().split(/\s+/);
          return [name, sources];
        }),
      );
      for (const name of ['frame-ancestors', 'object-src', 'base-uri']) {
        if (directives.get(name)?.join(' ') !== "'none'") {
          fail(`${where}: ${name} is not 'none' in ${JSON.stringify(policy)}`);
        }
      }
      const scriptSources = directives.get('script-src') ?? [];
      if (scriptSources.includes("'unsafe-inline'") || scriptSources.includes("'unsafe-eval'")) {
        fail(`${where}: script-src allows inline or evaluated code: ${JSON.stringify(policy)}`);
      }
      const nonce = scriptSources.map((source) => /^'nonce-(.+)'$/.exec(source)?.[1]).find(Boolean);
      if (!nonce) fail(`${where}: script-src carries no nonce: ${JSON.stringify(policy)}`);
      nonces.add(nonce);

      const scripts = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)];
      if (scripts.length === 0) {
        fail(`${where}: the document has no scripts, so this check would pass vacuously`);
      }
      for (const [, attributes, body] of scripts) {
        if (attributes.includes(`nonce="${nonce}"`)) continue;
        const hash = `'sha256-${createHash('sha256').update(body).digest('base64')}'`;
        if (attributes.includes('src=') || !scriptSources.includes(hash)) {
          fail(`${where}: the policy does not allow <script${attributes}>`);
        }
      }
      asset ??= firstMatch(html, /src="([^"]*\/_next\/static\/[^"]*\.js)"/);
    }
    if (nonces.size !== documents.length) {
      fail('two documents were given the same nonce');
    }

    if (!asset) fail('no script asset to read the static headers from');
    const response = await fetch(`${origin}${asset}`);
    await response.arrayBuffer();
    if (response.status !== 200) {
      fail(`GET ${asset} answered ${response.status}\n${server.logs.join('')}`);
    }
    assertStaticSecurityHeaders(`security headers of ${asset}`, response.headers);
  } finally {
    await server.stop();
  }
}

/** Next runs `src/instrumentation.ts` when the server starts, which only a built server shows. */
async function assertRequestGuard() {
  const server = await startServer(DEPLOYMENTS[0].env);
  const url = `http://127.0.0.1:${server.port}/deployment`;
  try {
    await waitForResponse(url, { server });
    const response = await fetch(url, { headers: { cookie: 'a=1;'.repeat(300) } });
    await response.arrayBuffer();
    if (response.status !== 431) {
      fail(`request guard: a request with 300 cookies answered ${response.status}, not 431`);
    }
  } finally {
    await server.stop();
  }
}

async function main() {
  buildStandalone({ name: WEB, apiUrl }, { env: productionBuildEnvironment(), stdio: 'pipe' });

  for (const target of DEPLOYMENTS) {
    assertRendered(target, await render(target.env));
    const answer = await render(target.env, '/deployment');
    if (answer.status !== 200 || JSON.parse(answer.html).version !== target.version) {
      fail(`/deployment answered ${answer.status} ${answer.html}`);
    }
  }

  const unconfigured = await render({ AGENT_SESSION_SECRET: SENTINEL });
  assertIdentity('unconfigured', unconfigured, NEUTRAL);
  if (!textOf(unconfigured.html, 'footer').includes('Not available')) {
    fail('unconfigured: the footer must not invent deployment metadata');
  }

  await assertSavedConfigRequestScope();
  await assertSecurityHeaders();
  await assertRequestGuard();
  assertBundleIsClean();

  const broken = await render({ ...DEPLOYMENTS[0].env, AGENT_WEB_STATUS_URL: 'not-a-url' });
  if (broken.status < 500) {
    fail(
      `an invalid AGENT_WEB_STATUS_URL answered ${broken.status}; it must fail the ` +
        'request rather than be read as unset',
    );
  }

  console.log(
    `Runtime site config: ${DEPLOYMENTS.length} configured deployments and 1 unconfigured, ` +
      'all correct.',
  );
}

async function run() {
  if (!process.argv.includes('--saved-config-only')) return main();
  await assertSavedConfigRequestScope();
  console.log(
    'Runtime site config: one fetch per request, fresh edits, and concurrent pages correct.',
  );
}

// Ending the process also closes whatever a failed check left open.
await run().catch((error) => {
  if (!(error instanceof FailedCheck)) console.error(error);
  process.exit(1);
});
