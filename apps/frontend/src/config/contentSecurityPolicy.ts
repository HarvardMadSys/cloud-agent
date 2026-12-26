// The Content-Security-Policy on every document: the second line behind the rule that model output
// and repository content never become script (`Markdown.untrusted.test.tsx`).
//
// Scripts are allowed by a nonce per request, because Next renders inline bootstrap scripts of its
// own and `'unsafe-inline'` would allow what the policy exists to stop. The middleware puts the
// policy on the request too: Next reads the nonce from there. `'strict-dynamic'` extends the trust
// to the chunks those scripts load. The boot script is a fixed string, so it is allowed by its
// hash.
//
// style-src needs `'unsafe-inline'` for React's `style` attributes and the toaster's stylesheet.
// img-src allows `data:` for avatars, `blob:` for workspace previews, `https:` for the MCP
// Registry's publisher-chosen icons (Markdown images are never fetched) and the control plane for
// the Team page's photos.

import { agentApiBase } from '@/config/env';
import { bootScript } from '@/lib/bootScript';

interface ContentSecurityPolicyOptions {
  nonce: string;
  bootScriptHash: string;
  /** An absolute URL adds its origin to connect-src and img-src. */
  apiBase?: string;
  /** `next dev` evaluates code from strings; never true in a built image. */
  development?: boolean;
  /** Compile WebAssembly, which is still not code from strings. */
  webAssembly?: boolean;
  /** Origins besides this one that the document's forms may post to. */
  formTargets?: string[];
}

export const GITHUB_APP_SETUP_PATH = '/admin/settings/github-app';

/**
 * GitHub's App-manifest flow is a form post. A policy belongs to the document it arrived with, so
 * the setup page is reached by a full page load.
 */
export function formActionFor(pathname: string): string[] {
  const path = pathname.replace(/\/+$/, '');
  return path === GITHUB_APP_SETUP_PATH ? ['https://github.com'] : [];
}

/** VS Code's syntax highlighter is WebAssembly. Its page, too, is reached by a full page load. */
export function runsWebAssembly(pathname: string): boolean {
  return pathname.startsWith('/vscode/');
}

/** Null for a same-origin prefix. */
function crossOriginApi(apiBase: string): string | null {
  if (!/^https?:\/\//i.test(apiBase)) return null;
  try {
    return new URL(apiBase).origin;
  } catch {
    return null;
  }
}

export function contentSecurityPolicy({
  nonce,
  bootScriptHash,
  apiBase = agentApiBase,
  development = false,
  webAssembly = false,
  formTargets = [],
}: ContentSecurityPolicyOptions): string {
  const apiOrigin = crossOriginApi(apiBase);
  const api = ["'self'", ...(apiOrigin ? [apiOrigin] : [])];
  const directives: [string, string[]][] = [
    ['default-src', ["'self'"]],
    [
      'script-src',
      [
        // The fallback for a browser that predates 'strict-dynamic'.
        "'self'",
        `'nonce-${nonce}'`,
        `'${bootScriptHash}'`,
        "'strict-dynamic'",
        ...(webAssembly ? ["'wasm-unsafe-eval'"] : []),
        ...(development ? ["'unsafe-eval'"] : []),
      ],
    ],
    ['style-src', ["'self'", "'unsafe-inline'"]],
    ['img-src', [...api, 'data:', 'blob:', 'https:']],
    ['connect-src', api],
    // The Turnstile challenge on the sign-up and phone-code forms.
    ['frame-src', ["'self'", 'https://challenges.cloudflare.com']],
    ['object-src', ["'none'"]],
    ['base-uri', ["'none'"]],
    ['form-action', ["'self'", ...formTargets]],
    ['frame-ancestors', ["'none'"]],
  ];
  return directives.map(([name, sources]) => `${name} ${sources.join(' ')}`).join('; ');
}

export function createNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

let bootHash: Promise<string> | null = null;

export function bootScriptHash(): Promise<string> {
  bootHash ??= crypto.subtle
    .digest('SHA-256', new TextEncoder().encode(bootScript()))
    .then((digest) => `sha256-${btoa(String.fromCharCode(...new Uint8Array(digest)))}`);
  return bootHash;
}
