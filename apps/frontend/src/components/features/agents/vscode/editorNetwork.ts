// The network as VS Code's own modules have it: `scripts/vscode-network-loader.js` gives them these
// names in place of the browser's.
//
// An extension runs with no access to the page, but VS Code fetches addresses for it: a command of
// its own does (`_workbench.fetchJSON`), and so does its file system for `https:`. From this page
// that would be the control plane, as the signed-in owner.

import { EXTENSION_REGISTRY_ORIGINS } from '@/config/extensionRegistry';

const ASSETS = '/_next/static/';

export async function fetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const { href, origin, pathname } = new URL(
    input instanceof Request ? input.url : input,
    globalThis.location.href,
  );
  const asset = origin === globalThis.location.origin && pathname.startsWith(ASSETS);
  if (!asset && !EXTENSION_REGISTRY_ORIGINS.includes(origin)) {
    throw new TypeError(`VS Code may not fetch ${href}`);
  }
  return globalThis.fetch(input, { ...init, credentials: 'omit' });
}

export const XMLHttpRequest = undefined;
export const WebSocket = undefined;
