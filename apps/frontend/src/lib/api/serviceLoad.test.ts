import { expect, it, vi } from 'vitest';
import { contractErrors } from './__tests__/contract';
import { fetchWithAuth } from './client';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

const { getServiceLoad } = await vi.importActual<typeof import('./serviceLoad')>('./serviceLoad');

it('reads the level from the published route, uncached', async () => {
  vi.mocked(fetchWithAuth).mockResolvedValueOnce(
    new Response(JSON.stringify({ level: 'busy' }), { status: 200 }),
  );
  expect(await getServiceLoad()).toBe('busy');
  const [called, init] = vi.mocked(fetchWithAuth).mock.calls.at(-1)!;
  expect(called).toBe('/v1/agent/service-load');
  expect(init?.cache).toBe('no-store');
  expect(contractErrors('GET', called)).toEqual([]);
});
