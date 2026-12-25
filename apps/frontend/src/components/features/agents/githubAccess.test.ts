import { beforeEach, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/agents', () => ({ getAgentIntegrations: vi.fn() }));

import { getAgentIntegrations } from '@/lib/api/agents';
import { githubAccessUrl } from './githubAccess';

const CONNECT = 'https://github.com/login/oauth/authorize?state=c';
const MANAGE = 'https://github.com/apps/example/installations/new?state=m';

const github = (accounts: string[], manage: string | null = MANAGE) =>
  vi.mocked(getAgentIntegrations).mockResolvedValue({
    providers: [
      {
        provider: 'github',
        connect_url: CONNECT,
        manage_url: manage,
        accounts: accounts.map((id) => ({ id, label: id })),
      },
    ],
  } as never);

beforeEach(() => vi.mocked(getAgentIntegrations).mockReset());

it('opens the App’s installation page for an owner with an installation', async () => {
  github(['77']);
  expect(await githubAccessUrl('manage')).toBe(MANAGE);
});

// GitHub sends no browser back from the page of an App that is installed already.
it('connects again while no installation is recorded', async () => {
  github([]);
  expect(await githubAccessUrl('manage')).toBe(CONNECT);
});

it('connects where nothing can be managed', async () => {
  github([], null);
  expect(await githubAccessUrl('manage')).toBe(CONNECT);
});
