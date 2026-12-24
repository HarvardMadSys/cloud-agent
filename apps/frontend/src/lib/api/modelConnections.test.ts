import { beforeEach, describe, expect, it, vi } from 'vitest';
import { expectRequestsMatchContract } from './__tests__/contract';
import { fetchWithAuth } from './client';
import { recheckConnectionModel } from './modelConnectionEdits';
import { type ModelConnection } from './modelConnections';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

const connection: ModelConnection = {
  id: `mconn_${'a'.repeat(32)}`,
  name: 'Provider',
  base_url: 'https://provider.example/v1',
  models: ['vendor/model-a'],
  enabled: true,
  has_api_key: true,
  model_status: [],
  runtimes: [],
  relayed: false,
  created_at: '2026-12-21T00:00:00Z',
  updated_at: '2026-12-21T00:00:00Z',
};

describe('model connection API client', () => {
  beforeEach(() => {
    vi.mocked(fetchWithAuth).mockReset();
    vi.mocked(fetchWithAuth).mockImplementation(
      async () => new Response(JSON.stringify(connection)),
    );
  });

  it('re-checks one model by id in the body, which may hold a slash', async () => {
    await expect(recheckConnectionModel(connection.id, 'vendor/model-a')).resolves.toEqual(
      connection,
    );

    const [path, init] = vi.mocked(fetchWithAuth).mock.calls[0];
    expect(path).toBe(`/v1/agent/model-connections/${connection.id}/recheck`);
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ model: 'vendor/model-a' });
    expectRequestsMatchContract();
  });
});
