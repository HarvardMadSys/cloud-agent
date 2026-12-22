import { afterEach, describe, expect, it, vi } from 'vitest';

import { expectRequestsMatchContract } from './__tests__/contract';
import { getAdminOverview, getAdminOverviewTopUsers, getSecurityChecks } from './adminOverview';
import * as client from './client';

vi.mock('./client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

afterEach(() => vi.clearAllMocks());

describe('admin overview client', () => {
  it('reads the overview route uncached, as the contract serves it', async () => {
    vi.mocked(client.fetchWithAuth).mockResolvedValue(
      new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
    );
    const controller = new AbortController();

    await getAdminOverview(controller.signal);

    const [, path, init] = vi.mocked(client.fetchWithAuth).mock.calls[0];
    expect(path).toBe('/admin/agent/overview');
    expect(init).toEqual({ signal: controller.signal, cache: 'no-store' });
    expectRequestsMatchContract();
  });

  it('reads the top token users from their own overview route, uncached', async () => {
    vi.mocked(client.fetchWithAuth).mockResolvedValue(
      new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
    );
    const controller = new AbortController();

    await getAdminOverviewTopUsers(controller.signal);

    const [, path, init] = vi.mocked(client.fetchWithAuth).mock.calls[0];
    expect(path).toBe('/admin/agent/overview/top-users');
    expect(init).toEqual({ signal: controller.signal, cache: 'no-store' });
    expectRequestsMatchContract();
  });

  it('reads the security checklist uncached, as the contract serves it', async () => {
    vi.mocked(client.fetchWithAuth).mockResolvedValue(
      new Response('{}', { headers: { 'Content-Type': 'application/json' } }),
    );
    const controller = new AbortController();

    await getSecurityChecks(controller.signal);

    const [, path, init] = vi.mocked(client.fetchWithAuth).mock.calls[0];
    expect(path).toBe('/admin/agent/overview/security-checks');
    expect(init).toEqual({ signal: controller.signal, cache: 'no-store' });
    expectRequestsMatchContract();
  });
});
