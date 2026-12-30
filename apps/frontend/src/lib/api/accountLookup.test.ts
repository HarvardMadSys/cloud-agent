import { afterEach, expect, it, vi } from 'vitest';

import { findAccounts, lookupAccounts } from './accountLookup';

vi.unmock('@/lib/api/accountLookup');

afterEach(() => vi.unstubAllGlobals());

const answering = (status: number, body: unknown) => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetch);
  return () => String(fetch.mock.calls[0][0]);
};

it('asks for the accounts behind ids, or for a few that words find', async () => {
  const byId = answering(200, { accounts: [] });
  await lookupAccounts(['01A', '01B']);
  expect(byId()).toMatch(/\/v1\/admin\/accounts\/lookup\?id=01A&id=01B$/);
  const byWords = answering(200, { accounts: [] });
  await findAccounts('ada & co', 6);
  expect(byWords()).toMatch(/\/v1\/admin\/accounts\/lookup\?q=ada\+%26\+co&limit=6$/);
});

it('fails where the control plane is of a release that looks up ids alone', async () => {
  answering(422, { detail: [{ type: 'missing', loc: ['query', 'id'], msg: 'Field required' }] });
  await expect(findAccounts('ada', 6)).rejects.toThrow('id: Field required');
});
