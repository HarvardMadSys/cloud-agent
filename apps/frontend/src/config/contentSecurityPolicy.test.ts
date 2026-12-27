import { createHash } from 'node:crypto';

import { NextRequest } from 'next/server';
import { describe, expect, it } from 'vitest';

import {
  bootScriptHash,
  contentSecurityPolicy,
  createNonce,
  formActionFor,
  extensionHostPolicy,
  isVsCode,
} from '@/config/contentSecurityPolicy';
import { EXTENSION_REGISTRY_ORIGINS } from '@/config/extensionRegistry';
import { bootScript } from '@/lib/bootScript';
import { middleware } from '@/middleware';

function directives(policy: string): Map<string, string[]> {
  return new Map(
    policy.split(';').map((directive) => {
      const [name, ...sources] = directive.trim().split(/\s+/);
      return [name, sources];
    }),
  );
}

const BASE = { nonce: 'bm9uY2U=', bootScriptHash: 'sha256-dGhlbWU=' };

describe('contentSecurityPolicy', () => {
  it('allows scripts by nonce and hash, never inline or evaluated code', () => {
    const scripts = directives(contentSecurityPolicy({ ...BASE, apiBase: '/api' })).get(
      'script-src',
    );

    expect(scripts).toEqual([
      "'self'",
      "'nonce-bm9uY2U='",
      "'sha256-dGhlbWU='",
      "'strict-dynamic'",
    ]);
  });

  it('refuses framing, plugins and a rewritten base URL', () => {
    const policy = directives(contentSecurityPolicy({ ...BASE, apiBase: '/api' }));

    expect(policy.get('frame-ancestors')).toEqual(["'none'"]);
    expect(policy.get('frame-src')).toEqual(["'self'", 'https://challenges.cloudflare.com']);
    expect(policy.get('object-src')).toEqual(["'none'"]);
    expect(policy.get('base-uri')).toEqual(["'none'"]);
    expect(policy.get('form-action')).toEqual(["'self'"]);
    expect(policy.get('default-src')).toEqual(["'self'"]);
  });

  it('lets forms post to GitHub on the GitHub App setup page alone', () => {
    expect(formActionFor('/admin/settings/github-app')).toEqual(['https://github.com']);
    expect(formActionFor('/admin/settings/github-app/')).toEqual(['https://github.com']);
    for (const other of ['/admin/settings', '/admin/settings/github-app/x', '/', '/connected']) {
      expect(formActionFor(other)).toEqual([]);
    }
    const policy = contentSecurityPolicy({
      ...BASE,
      apiBase: '/api',
      formTargets: ['https://github.com'],
    });
    expect(directives(policy).get('form-action')).toEqual(["'self'", 'https://github.com']);
  });

  it('compiles WebAssembly on the VS Code page alone, and evaluates no code there either', () => {
    expect(isVsCode('/vscode/ajob_1')).toBe(true);
    for (const other of ['/', '/ajob_1', '/vscode', '/admin/settings']) {
      expect(isVsCode(other)).toBe(false);
    }
    const policy = contentSecurityPolicy({ ...BASE, apiBase: '/api', vsCode: true });
    const scripts = directives(policy).get('script-src');
    expect(scripts).toContain("'wasm-unsafe-eval'");
    expect(scripts).not.toContain("'unsafe-eval'");
  });

  it('lets the VS Code page read the extension registry and the icon fonts there', () => {
    const policy = directives(contentSecurityPolicy({ ...BASE, apiBase: '/api', vsCode: true }));
    for (const name of ['connect-src', 'font-src']) {
      expect(policy.get(name)).toEqual(["'self'", ...EXTENSION_REGISTRY_ORIGINS]);
    }
  });

  it('gives the frame that extensions run in no origin, and the registry alone', () => {
    const policy = directives(extensionHostPolicy());
    expect(policy.get('sandbox')).toEqual(['allow-scripts']);
    expect(policy.get('connect-src')).toEqual(EXTENSION_REGISTRY_ORIGINS);
    expect(policy.get('frame-ancestors')).toEqual(["'self'"]);
    const page = contentSecurityPolicy({ ...BASE, apiBase: '/api' });
    for (const origin of EXTENSION_REGISTRY_ORIGINS) expect(page).not.toContain(origin);
  });

  it('allows the images the app shows: avatars, previews and registry icons', () => {
    const images = directives(contentSecurityPolicy({ ...BASE, apiBase: '/api' })).get('img-src');

    expect(images).toEqual(["'self'", 'data:', 'blob:', 'https:']);
  });

  it.each(['', '/agents/api'])('connects to its own origin for the prefix %j', (apiBase) => {
    expect(directives(contentSecurityPolicy({ ...BASE, apiBase })).get('connect-src')).toEqual([
      "'self'",
    ]);
  });

  it('adds the control plane origin when the API is built cross-origin', () => {
    const policy = contentSecurityPolicy({ ...BASE, apiBase: 'https://api.example.org/agents' });

    expect(directives(policy).get('connect-src')).toEqual(["'self'", 'https://api.example.org']);
  });

  it("shows the control plane's photos from a cross-origin API without HTTPS", () => {
    const policy = contentSecurityPolicy({ ...BASE, apiBase: 'http://localhost:8000' });

    expect(directives(policy).get('img-src')).toContain('http://localhost:8000');
  });

  it('adds evaluated code only for next dev', () => {
    const development = directives(
      contentSecurityPolicy({ ...BASE, apiBase: '/api', development: true }),
    );

    expect(development.get('script-src')).toContain("'unsafe-eval'");
    expect(development.get('script-src')).not.toContain("'unsafe-inline'");
  });
});

describe('the policy inputs', () => {
  it('hashes exactly the boot script the root layout inlines', async () => {
    const expected = createHash('sha256').update(bootScript()).digest('base64');

    expect(await bootScriptHash()).toBe(`sha256-${expected}`);
  });

  it('draws a fresh 128-bit nonce Next can read back', () => {
    const first = createNonce();

    expect(Buffer.from(first, 'base64')).toHaveLength(16);
    expect(createNonce()).not.toBe(first);
    // Next's own pattern for the nonce it extracts from the request's policy.
    expect(`'nonce-${first}'`).toMatch(/^'nonce-([A-Za-z0-9+/_-]+={0,2})'$/);
  });
});

describe('middleware', () => {
  function nonceOf(policy: string | null): string | undefined {
    return directives(policy ?? '')
      .get('script-src')
      ?.map((source) => /^'nonce-(.+)'$/.exec(source)?.[1])
      .find(Boolean);
  }

  it('gives the response and the render the same policy, with a nonce of its own', async () => {
    const request = new NextRequest('http://localhost/agents/login', {
      // A client cannot choose the nonce the page is rendered with.
      headers: { 'content-security-policy': "script-src 'nonce-chosen'" },
    });

    const response = await middleware(request);
    const sent = response.headers.get('content-security-policy');
    // `NextResponse.next({ request })` hands the rewritten request headers to
    // the render through these, which is where Next reads the nonce from.
    const rendered = response.headers.get('x-middleware-request-content-security-policy');

    expect(sent).not.toBeNull();
    expect(rendered).toBe(sent);
    expect(nonceOf(sent)).toBeDefined();
    expect(nonceOf(sent)).not.toBe('chosen');
    expect(directives(sent ?? '').get('script-src')).toContain(`'${await bootScriptHash()}'`);
  });

  it('adds GitHub as a form target only for the setup page', async () => {
    const setup = await middleware(new NextRequest('http://localhost/admin/settings/github-app'));
    const settings = await middleware(new NextRequest('http://localhost/admin/settings'));

    expect(
      directives(setup.headers.get('content-security-policy') ?? '').get('form-action'),
    ).toEqual(["'self'", 'https://github.com']);
    expect(
      directives(settings.headers.get('content-security-policy') ?? '').get('form-action'),
    ).toEqual(["'self'"]);
  });

  it('draws a different nonce for every request', async () => {
    const first = await middleware(new NextRequest('http://localhost/'));
    const second = await middleware(new NextRequest('http://localhost/'));

    expect(nonceOf(first.headers.get('content-security-policy'))).not.toBe(
      nonceOf(second.headers.get('content-security-policy')),
    );
  });
});
