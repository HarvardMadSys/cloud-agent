import { describe, expect, it, vi } from 'vitest';
import { contractErrors } from './__tests__/contract';
import { fetchWithAuth } from './client';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

const { getAdminQueueStatus, getQueueStatus } =
  await vi.importActual<typeof import('./queueStatus')>('./queueStatus');

describe('queue status reads', () => {
  it.each([
    [
      'owner',
      () => getQueueStatus('ajob_1'),
      '/v1/agent/queue-status?job_id=ajob_1',
      {
        stalled: null,
        at_running_turn_cap: false,
        waits_for_server_update: false,
        waits_for_removed_server: false,
        waits_for_disk_space: false,
        sandbox_restore_failed: false,
      },
    ],
    [
      'admin',
      getAdminQueueStatus,
      '/admin/agent/queue-status',
      { alarm: '', queue: {}, checked_at: '2026-12-21T00:00:00Z' },
    ],
  ] as const)('the %s read calls the published route uncached', async (_, read, path, body) => {
    vi.mocked(fetchWithAuth).mockResolvedValueOnce(
      new Response(JSON.stringify(body), { status: 200 }),
    );
    expect(await read()).toEqual(body);
    const [called, init] = vi.mocked(fetchWithAuth).mock.calls.at(-1)!;
    expect(called).toBe(path);
    expect(init?.cache).toBe('no-store');
    expect(contractErrors('GET', called)).toEqual([]);
  });
});
