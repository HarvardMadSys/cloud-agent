// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAgentConfig } from '@/lib/api/agents';
import { listEnvironments } from '@/lib/api/environments';
import { listOwnJoinRequests, listTeams, type Team } from '@/lib/api/teams';
import { agentConfig } from '@/test/connectionConfig';
import { globalEnvironment, savedEnvironment } from '@/test/environments';
import { ownTeams } from '../accountReads';
import { EnvironmentManager } from './EnvironmentManager';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'alice' }));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
vi.mock('@/lib/api/environments', () => ({ listEnvironments: vi.fn() }));
vi.mock('@/lib/api/teams', () => ({ listTeams: vi.fn(), listOwnJoinRequests: vi.fn() }));
vi.mock('./EnvironmentDialog', () => ({
  EnvironmentDialog: ({ teams, repos }: { teams: { name: string }[]; repos: string[] }) => (
    <p role="dialog">{[...teams.map(({ name }) => name), ...repos].join(', ')}</p>
  ),
}));

const never = new Promise<never>(() => undefined);

afterEach(() => {
  cleanup();
  clearAccountResources();
});

/** What a new environment can be made for, as the page opens. */
async function offered() {
  const page = render(<EnvironmentManager />);
  await screen.findByText('Development');
  await act(async () => undefined);
  fireEvent.click(screen.getByRole('button', { name: 'New environment' }));
  const { textContent } = screen.getByRole('dialog');
  page.unmount();
  return textContent;
}

it('opens with the last teams and repositories, without a team that was left since', async () => {
  vi.mocked(listEnvironments).mockResolvedValue({
    snapshots_enabled: false,
    globals: globalEnvironment(),
    environments: [savedEnvironment({ name: 'Development', repo: 'org/web' })],
  });
  vi.mocked(getAgentConfig).mockResolvedValueOnce(agentConfig({ repos: ['org/web'] }));
  vi.mocked(listOwnJoinRequests).mockResolvedValue([]);
  vi.mocked(listTeams).mockResolvedValueOnce([
    { id: 'team-1', name: 'Platform', role: 'admin' } as Team,
    { id: 'team-2', name: 'Research', role: 'member' } as Team,
  ]);
  expect(await offered()).toBe('Platform, org/web');

  vi.mocked(getAgentConfig).mockReturnValue(never);
  vi.mocked(listTeams).mockReturnValue(never);
  expect(await offered()).toBe('Platform, org/web');

  // What the Teams page does once a team has been left.
  ownTeams.forget('alice');
  expect(await offered()).toBe('org/web');
});
