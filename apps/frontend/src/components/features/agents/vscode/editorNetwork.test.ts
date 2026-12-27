import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { fetch } from './editorNetwork';

const APP = 'https://agents.example.org';
const sent = vi.fn(async () => new Response('ok'));

beforeEach(() => {
  vi.stubGlobal('location', new URL(`${APP}/vscode/ajob_1`));
  vi.stubGlobal('fetch', sent);
});

afterEach(() => {
  vi.unstubAllGlobals();
  sent.mockClear();
});

it.each([
  '/api/v1/agent/jobs',
  `${APP}/api/v1/agent/jobs`,
  `${APP}/_next/static/../../api/v1/agent/jobs`,
  `${APP}/vscode/ajob_2`,
  'http://open-vsx.org/x',
  'https://open-vsx.org.example.org/x',
  'data:text/plain,x',
])('refuses %s, which an extension may have named', async (address) => {
  await expect(fetch(address)).rejects.toThrow('VS Code may not fetch');
  await expect(fetch(new Request(new URL(address, APP)))).rejects.toThrow('VS Code may not fetch');
  expect(sent).not.toHaveBeenCalled();
});

it.each(['/_next/static/media/onig.wasm', 'https://open-vsx.org/vscode/gallery/extensionquery'])(
  'reads %s without the owner’s session',
  async (address) => {
    await fetch(address, { method: 'POST', credentials: 'include' });
    expect(sent).toHaveBeenCalledWith(address, { method: 'POST', credentials: 'omit' });
  },
);
