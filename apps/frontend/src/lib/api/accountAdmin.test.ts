import { beforeEach, describe, expect, it, vi } from 'vitest';
import { expectRequestsMatchContract } from './__tests__/contract';
import {
  getAccount,
  getAccountImpact,
  getProviderLinks,
  listAccountCredentials,
} from './accountAdmin';
import { fetchWithAuth } from './client';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

describe('account administration API client', () => {
  beforeEach(() => {
    vi.mocked(fetchWithAuth).mockReset();
    vi.mocked(fetchWithAuth).mockImplementation(
      async () => new Response(JSON.stringify({ id: '01ACCOUNT' })),
    );
  });

  it('reads one account at its own address, as the server serves it', async () => {
    await getAccount('01ACCOUNT');
    const [, path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(path).toBe('/v1/admin/accounts/01ACCOUNT');
    expect(init?.method).toBeUndefined();
    expectRequestsMatchContract();
  });

  it("reads what an account connected at the account's address, as the server serves it", async () => {
    await listAccountCredentials('01ACCOUNT');
    const [, path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(path).toBe('/v1/admin/accounts/01ACCOUNT/credentials');
    expect(init?.method).toBeUndefined();
    expectRequestsMatchContract();
  });

  it('counts what an action would reach at the account’s impact, as the server serves it', async () => {
    await getAccountImpact('01ACCOUNT');
    const [, path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(path).toBe('/v1/admin/accounts/01ACCOUNT/impact');
    expect(init?.method).toBeUndefined();
    expectRequestsMatchContract();
  });

  it('counts the accounts linked at an issuer, the issuer sent as a query', async () => {
    await getProviderLinks('https://id.example.edu/realms/a b');
    const [, path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(path).toBe(
      '/v1/admin/accounts/provider-links?issuer=https%3A%2F%2Fid.example.edu%2Frealms%2Fa+b',
    );
    expect(init?.method).toBeUndefined();
    expectRequestsMatchContract();
  });
});
