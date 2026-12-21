import { beforeEach, describe, expect, it, vi } from 'vitest';
import { expectRequestsMatchContract } from './__tests__/contract';
import { getAccount, listAccountCredentials } from './accountAdmin';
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
});
