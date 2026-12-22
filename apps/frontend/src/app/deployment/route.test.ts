import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const { connection } = vi.hoisted(() => ({ connection: vi.fn() }));

vi.mock('server-only', () => ({}));
vi.mock('next/server', () => ({ connection }));
// React's RSC `cache` is missing from this suite's React 18.
vi.mock('react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react')>()),
  cache: <T>(reader: T): T => reader,
}));

import { GET } from './route';

beforeEach(() => {
  connection.mockReset().mockResolvedValue(undefined);
});

afterEach(() => {
  vi.unstubAllEnvs();
});

it('answers the deployment the server runs, read for each request and never cached', async () => {
  vi.stubEnv('AGENT_DEPLOYMENT_SHA', ' abc1234 ');
  const first = await GET();
  expect(connection).toHaveBeenCalledTimes(1);
  expect(first.headers.get('cache-control')).toBe('no-store');
  expect(await first.json()).toEqual({ version: 'abc1234' });

  vi.stubEnv('AGENT_DEPLOYMENT_SHA', 'def5678');
  expect(await (await GET()).json()).toEqual({ version: 'def5678' });
});

it('answers an empty version when the deployment names none', async () => {
  vi.stubEnv('AGENT_DEPLOYMENT_SHA', '');
  expect(await (await GET()).json()).toEqual({ version: '' });
});

it('waits for the request before reading the environment', async () => {
  vi.stubEnv('AGENT_DEPLOYMENT_SHA', 'build-time');
  connection.mockImplementation(async () => {
    vi.stubEnv('AGENT_DEPLOYMENT_SHA', 'request-time');
  });
  expect(await (await GET()).json()).toEqual({ version: 'request-time' });
});
