import { afterEach, describe, expect, it, vi } from 'vitest';

import * as client from './client';
import {
  extendComputeAllocation,
  importComputeResource,
  removeComputeConnection,
  removeComputeServer,
  saveComputeConnection,
  type ServerRequest,
} from './compute';

function stub(status = 200, body: unknown = {}) {
  return vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  );
}

afterEach(() => vi.restoreAllMocks());

describe('compute API contracts', () => {
  it('forces a removal only when asked, at the same reviewed revision', async () => {
    const fetch = stub(200, { removed: true });

    await removeComputeServer('resource/one', 4, { force: true });

    expect(fetch.mock.calls[0][0]).toBe('/admin/agent/servers/resource%2Fone?force=true');
    expect(fetch.mock.calls[0][1]?.method).toBe('DELETE');
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ expected_revision: 4 });
  });

  it('removes the encoded account or SSH key at the reviewed revision', async () => {
    const fetch = stub(200, { removed: true });

    await expect(removeComputeConnection('key/one', 2)).resolves.toEqual({ removed: true });

    expect(fetch.mock.calls[0][0]).toBe('/admin/agent/compute-connections/key%2Fone');
    expect(fetch.mock.calls[0][1]?.method).toBe('DELETE');
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ expected_revision: 2 });
  });

  it('writes secrets only in an authenticated connection body and omits provider on update', async () => {
    const fetch = stub();
    await saveComputeConnection(
      {
        name: 'Cloud account',
        provider_id: 'cloudlab',
        configuration: {},
        secret: 'secret-token',
        expected_revision: 3,
      },
      'connection/one',
    );
    expect(fetch.mock.calls[0][0]).toBe('/admin/agent/compute-connections/connection%2Fone');
    expect(fetch.mock.calls[0][1]?.method).toBe('PATCH');
    const body = JSON.parse(String(fetch.mock.calls[0][1]?.body));
    expect(body).toEqual({
      name: 'Cloud account',
      configuration: {},
      secret: 'secret-token',
      expected_revision: 3,
    });
    expect(String(fetch.mock.calls[0][0])).not.toContain('secret-token');
  });

  it('imports observation without any SSH deployment fields', async () => {
    const fetch = stub();
    const request: ServerRequest = {
      request_id: 'request-a',
      name: 'Imported lab',
      provider_id: 'cloudlab',
      mode: 'attach',
      connection_id: 'account-a',
      deployment_profile: 'secure-kata',
      configuration: { experiment_id: 'experiment-a' },
    };
    await importComputeResource(request);
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({
      request_id: 'request-a',
      name: 'Imported lab',
      provider_id: 'cloudlab',
      connection_id: 'account-a',
      configuration: { experiment_id: 'experiment-a' },
    });
  });

  it('surfaces safe typed conflict reasons returned by the backend', async () => {
    stub(409, {
      detail: {
        code: 'revision_conflict',
        message: 'Resource changed; review the current revision.',
      },
    });
    await expect(
      extendComputeAllocation('resource-a', {
        request_id: 'request-a',
        target_expires_at: '2026-10-06T08:00:00Z',
        reason: 'Finish evaluation',
      }),
    ).rejects.toMatchObject({
      statusCode: 409,
      message: 'Resource changed; review the current revision.',
    });
  });
});
