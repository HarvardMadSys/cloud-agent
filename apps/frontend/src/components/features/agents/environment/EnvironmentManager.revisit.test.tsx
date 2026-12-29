// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { chooseOption } from '@/components/ui/__tests__/select';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { copyEnvironment, listEnvironments } from '@/lib/api/environments';
import { listOwnJoinRequests, listTeams, type Team } from '@/lib/api/teams';
import { agentConfig } from '@/test/connectionConfig';
import { deferred } from '@/test/deferred';
import { environmentList, globalEnvironment, savedEnvironment } from '@/test/environments';
import { ownTeams } from '../accountReads';
import { EnvironmentManager } from './EnvironmentManager';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'alice' }));
vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
vi.mock('@/lib/api/environments', () => ({
  copyEnvironment: vi.fn(),
  listEnvironments: vi.fn(),
}));
vi.mock('@/lib/api/teams', () => ({ listTeams: vi.fn(), listOwnJoinRequests: vi.fn() }));
vi.mock('./EnvironmentDialog', () => ({
  EnvironmentDialog: ({ teams, repos }: { teams: { name: string }[]; repos: string[] }) => (
    <p role="dialog">{[...teams.map(({ name }) => name), ...repos].join(', ')}</p>
  ),
}));

const never = new Promise<never>(() => undefined);
const platform = { id: 'team-1', name: 'Platform', role: 'admin' } as Team;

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
    platform,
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

it('lets go of what was chosen for a copy when the newest lists no longer have it', async () => {
  const environment = savedEnvironment({ name: 'Development', repo: 'org/web' });
  vi.mocked(listEnvironments).mockResolvedValue(environmentList(undefined, [environment]));
  vi.mocked(getAgentConfig).mockResolvedValueOnce(agentConfig({ repos: ['org/web', 'org/api'] }));
  vi.mocked(listOwnJoinRequests).mockResolvedValue([]);
  vi.mocked(listTeams).mockResolvedValueOnce([platform]);
  vi.mocked(copyEnvironment).mockReturnValue(never);
  await offered();

  const config = deferred<AgentConfigApi>();
  vi.mocked(getAgentConfig).mockReturnValue(config.promise);
  const teams = deferred<Team[]>();
  vi.mocked(listTeams).mockReturnValue(teams.promise);
  render(<EnvironmentManager />);
  fireEvent.click(screen.getByRole('button', { name: 'More actions for Development' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Copy' }));
  const repository = screen.getByLabelText('Repository');
  chooseOption(repository, 'org/api');
  chooseOption(screen.getByLabelText('Copy to'), /Platform/);
  await act(async () => {
    config.resolve(agentConfig({ repos: ['org/web'] }));
    teams.resolve([]);
  });
  expect(repository).toHaveTextContent('Choose repository');
  expect(screen.queryByLabelText('Copy to')).not.toBeInTheDocument();
  const copy = screen.getByRole('button', { name: 'Copy' });
  expect(copy).toBeDisabled();

  chooseOption(repository, 'org/web');
  fireEvent.click(copy);
  const [, , repo, , , team] = vi.mocked(copyEnvironment).mock.calls[0];
  expect({ repo, team }).toEqual({ repo: 'org/web', team: null });
});
