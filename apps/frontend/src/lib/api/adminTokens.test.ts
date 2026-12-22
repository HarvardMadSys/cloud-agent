import { afterEach, describe, expect, it, vi } from 'vitest';

import { expectRequestsMatchContract } from './__tests__/contract';
import { createAdminToken, listAdminTokens, revokeAdminToken } from './adminTokens';
import * as client from './client';

afterEach(() => vi.restoreAllMocks());

const ROOT = '/admin/agent/admin-tokens';
const JSON_HEADERS = { 'Content-Type': 'application/json' };

function answer(body: unknown, status = 200) {
  return vi
    .spyOn(client, 'fetchWithAuth')
    .mockImplementation(
      async () => new Response(JSON.stringify(body), { status, headers: JSON_HEADERS }),
    );
}

describe('admin tokens client', () => {
  it('sends only requests the server accepts', async () => {
    answer({ tokens: [] });
    await listAdminTokens();
    await createAdminToken({
      name: 'deploy-bot',
      purpose: 'Holds the host fence during deploys.',
      scope: 'deploy',
      expires_in_days: 90,
    });
    await revokeAdminToken('atk_01KQ');
    expect(vi.mocked(client.fetchWithAuth)).toHaveBeenCalledTimes(3);
    expectRequestsMatchContract();
  });

  it('creates a token with exactly what it is given', async () => {
    const fetch = answer({ token: {}, secret: 'caat1.x' }, 201);
    const input = {
      name: 'deploy-bot',
      purpose: 'Holds the host fence during deploys.',
      scope: 'deploy' as const,
      expires_in_days: 30,
    };

    const created = await createAdminToken(input);

    expect(created.secret).toBe('caat1.x');
    expect(fetch).toHaveBeenLastCalledWith(expect.any(String), ROOT, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify(input),
    });
  });

  it('revokes the token it names', async () => {
    const fetch = answer({ id: 'atk/1' });

    await revokeAdminToken('atk/1');

    expect(fetch).toHaveBeenLastCalledWith(expect.any(String), `${ROOT}/atk%2F1/revoke`, {
      method: 'POST',
    });
  });
});
