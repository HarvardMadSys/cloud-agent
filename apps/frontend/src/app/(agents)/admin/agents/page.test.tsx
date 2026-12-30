// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentRunnerHosts,
  setAgentRuntimeVersion,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import { getRuntimeUpgrades, getRuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';
import { APIError } from '@/lib/utils/errors';
import { openAbout } from '../aboutTestFixtures';
import { pool, runtimeUpgrade, server, upgrades } from './agentsTestFixtures';
import AdminAgentsPage from './page';

vi.mock('@/lib/api/admin', () => ({
  getAgentRunnerHosts: vi.fn(),
  setAgentRuntimeVersion: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
  })),
}));
vi.mock('@/lib/api/adminRuntimeUpgrades', () => ({
  getRuntimeUpgrades: vi.fn(),
  getRuntimeVersions: vi.fn(),
  requestRuntimeUpgrade: vi.fn(),
}));

const list = vi.mocked(getAgentRunnerHosts);
const setVersion = vi.mocked(setAgentRuntimeVersion);

const menu = () => screen.findByRole('combobox', { name: 'Claude Code version for new tasks' });
const shownMenu = () => screen.getByRole('combobox', { name: 'Claude Code version for new tasks' });
const confirm = (name: string) =>
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));

/** What each server holds of an agent. */
function openServers(name: RegExp): HTMLElement {
  // Under the agent's name too, where the table is too narrow for the column.
  fireEvent.click(screen.getAllByRole('button', { name })[0]);
  return screen.getByRole('dialog');
}

beforeEach(() => {
  list.mockReset().mockResolvedValue(pool());
  setVersion.mockReset();
  vi.mocked(getRuntimeUpgrades).mockReset().mockResolvedValue(upgrades([]));
  vi.mocked(getRuntimeVersions)
    .mockReset()
    .mockImplementation(async (runtime) => ({
      runtime,
      versions: [],
      deprecated: null,
      error: null,
    }));
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

describe('the version for new tasks', () => {
  it('offers the default before every version the servers hold', async () => {
    render(<AdminAgentsPage />);
    const select = await menu();
    expect(optionNames(select)).toEqual(['Default (2.1.220)', '2.1.220', '2.1.235']);
    expect(select).toHaveTextContent(/^Default \(2\.1\.220\)/);
    expect(openAbout('Agents')).toHaveTextContent('Tasks that already started, and their forks');
    expect(screen.getByRole('link', { name: 'Package registry' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=compute#application-setting-runtime_registry_url',
    );
  });

  it('is asked about before it is saved, and left as it was by Cancel', async () => {
    setVersion.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.235' } }));
    render(<AdminAgentsPage />);
    const select = await menu();
    act(() => select.focus());
    chooseOption(select, '2.1.235');
    const question = screen.getByRole('dialog', { name: 'Change Claude Code to 2.1.235?' });
    expect(question).toHaveTextContent('Now: Default (2.1.220). New: 2.1.235.');
    expect(question).toHaveTextContent('Tasks that already started keep their version.');
    expect(select).toHaveTextContent('2.1.235');
    confirm('Cancel');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(select).toHaveTextContent('Default (2.1.220)');
    expect(select).toHaveFocus();
    expect(setVersion).not.toHaveBeenCalled();

    chooseOption(select, '2.1.235');
    confirm('Change version');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(setVersion).toHaveBeenCalledExactlyOnceWith('claude-code', '2.1.235');
    expect(select).toHaveTextContent('2.1.235');
    expect(screen.getByRole('status')).toHaveTextContent('New Claude Code tasks use 2.1.235.');
  });

  it('says in its dialog why it was refused, and takes the choice again', async () => {
    setVersion
      .mockRejectedValueOnce(new APIError('conflict', 'Another admin changed it.', 409))
      .mockResolvedValueOnce(pool({ runtime_versions: { 'claude-code': '2.1.235' } }));
    render(<AdminAgentsPage />);
    chooseOption(await menu(), '2.1.235');
    confirm('Change version');
    expect(await screen.findByRole('alert')).toHaveTextContent('Another admin changed it.');
    confirm('Change version');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(setVersion).toHaveBeenCalledTimes(2);
  });

  it('stays in view when no server offers it any more, and can be cleared', async () => {
    list.mockResolvedValue(pool({ hosts: [], runtime_versions: { 'claude-code': '2.1.235' } }));
    setVersion.mockResolvedValue(pool({ hosts: [] }));
    render(<AdminAgentsPage />);
    const select = await menu();
    expect(select).toHaveTextContent('2.1.235 (unavailable)');
    expect(
      screen.getByText(
        'The saved version is no longer available. Servers use their installed default.',
      ),
    ).toBeInTheDocument();
    chooseOption(select, 'Default');
    confirm('Change version');
    await waitFor(() => expect(setVersion).toHaveBeenCalledWith('claude-code', null));
  });

  it('names a server that lacks it, before and after it is saved', async () => {
    const hosts = [
      server('runner-a'),
      server('runner-b', { runtime_versions_available: { 'claude-code': ['2.1.220'] } }),
    ];
    list.mockResolvedValue(pool({ hosts }));
    setVersion.mockResolvedValue(pool({ hosts, runtime_versions: { 'claude-code': '2.1.235' } }));
    render(<AdminAgentsPage />);
    const select = await menu();
    expect(
      screen.getAllByRole('button', { name: 'Claude Code on servers: All 2 online' }),
    ).not.toHaveLength(0);
    chooseOption(select, '2.1.235');
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'Not on runner-b: new tasks there would use 2.1.220.',
    );
    confirm('Change version');
    expect(
      await screen.findByText('Not on runner-b: new tasks there use 2.1.220.'),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole('button', { name: 'Claude Code on servers: 1 of 2 online' }),
    ).not.toHaveLength(0);
  });

  it('says nothing of a server that is offline and lacks it', async () => {
    const hosts = [
      server('runner-a'),
      server('runner-b', {
        status: 'offline',
        runtime_versions_available: { 'claude-code': ['2.1.220'] },
      }),
    ];
    list.mockResolvedValue(pool({ hosts }));
    vi.mocked(getRuntimeUpgrades).mockResolvedValue(upgrades([runtimeUpgrade()]));
    setVersion.mockResolvedValue(pool({ hosts, runtime_versions: { 'claude-code': '2.1.235' } }));
    render(<AdminAgentsPage />);
    const select = await menu();
    await screen.findAllByText('2.1.300');
    chooseOption(select, '2.1.235');
    expect(screen.getByRole('dialog')).not.toHaveTextContent(/runner-b|download/);
    confirm('Change version');
    // No online server has to download it, so new tasks get it at once.
    await waitFor(() => expect(setVersion).toHaveBeenCalledWith('claude-code', '2.1.235'));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByText(/runner-b/)).not.toBeInTheDocument();
  });

  it('says when the servers do not agree on a default', async () => {
    list.mockResolvedValue(
      pool({
        hosts: [
          server('runner-a'),
          server('runner-b', { runtime_versions: { 'claude-code': '2.1.235' } }),
        ],
      }),
    );
    render(<AdminAgentsPage />);
    expect(optionNames(await menu())[0]).toBe('Default (varies)');
  });

  it('has the focus where the address names the agent, as a result of the settings search does', async () => {
    window.history.replaceState(null, '', '/admin/agents#agent-version-claude-code');
    render(<AdminAgentsPage />);
    const select = await menu();
    await waitFor(() => expect(select).toHaveFocus());
  });
});

describe('the servers of an agent', () => {
  it('are listed with their default and every version they hold', async () => {
    list.mockResolvedValue(
      pool({
        hosts: [
          server('runner-a'),
          server('runner-b', { status: 'offline', runtime_versions_available: null }),
          server('runner-c', { status: 'disabled' }),
        ],
        runtime_versions: { 'claude-code': '2.1.235' },
      }),
    );
    vi.mocked(getRuntimeUpgrades).mockResolvedValue(upgrades([runtimeUpgrade()]));
    render(<AdminAgentsPage />);
    await menu();
    await screen.findAllByText('2.1.300');
    const servers = openServers(/^Claude Code on servers: 1 of 1 online/);
    expect(servers).toHaveTextContent('New tasks use: 2.1.235. Newest: 2.1.300.');
    expect(
      within(servers)
        .getAllByRole('row')
        .map(({ textContent }) => textContent),
    ).toEqual([
      'ServerDefaultAvailable versions',
      'runner-a2.1.2202.1.220, 2.1.235',
      'runner-boffline2.1.220Not reported',
    ]);
  });

  it('calls a silent server offline, as the page Servers does, whatever its last state was', async () => {
    const heard = (host: string, at: string) => server(host, { last_heartbeat_at: at });
    list.mockResolvedValue(
      pool({
        observed_at: '2026-10-10T10:00:00Z',
        hosts: [
          heard('runner-b', '2026-10-10T09:50:00Z'),
          heard('runner-a', '2026-10-10T09:59:50Z'),
        ],
      }),
    );
    render(<AdminAgentsPage />);
    await menu();
    const servers = openServers(/^Claude Code on servers: 1 of 1 online/);
    expect(
      within(servers)
        .getAllByRole('rowheader')
        .map(({ textContent }) => textContent),
    ).toEqual(['runner-a', 'runner-boffline']);
  });

  it('are listed for an agent whose versions no server has reported', async () => {
    list.mockResolvedValue(
      pool({ hosts: [server('runner-a', { runtime_versions_available: null })] }),
    );
    render(<AdminAgentsPage />);
    expect(optionNames(await menu())).toEqual(['Default (2.1.220)']);
    const servers = openServers(/^Claude Code on servers/);
    expect(
      within(servers).getByRole('row', { name: 'runner-a 2.1.220 Not reported' }),
    ).toBeInTheDocument();
  });
});

it('says when no server has reported a version', async () => {
  list.mockResolvedValue(pool({ hosts: [] }));
  render(<AdminAgentsPage />);
  expect(
    await screen.findByText('No server has reported available versions yet.'),
  ).toBeInTheDocument();
});

describe('reading the servers', () => {
  it('recovers from a failed first read without calling the list empty', async () => {
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    render(<AdminAgentsPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');
    expect(
      screen.queryByText('No server has reported available versions yet.'),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await menu();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the last answer when a poll fails, and says so', async () => {
    vi.useFakeTimers();
    render(<AdminAgentsPage />);
    await vi.waitFor(() => expect(shownMenu()).toBeInTheDocument());
    list.mockRejectedValue(new Error('Connection lost'));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Connection lost. The versions below are from the previous read.',
    );
    expect(shownMenu()).toBeInTheDocument();
  });

  it('keeps a choice that is being confirmed through a poll', async () => {
    vi.useFakeTimers();
    render(<AdminAgentsPage />);
    await vi.waitFor(() => expect(shownMenu()).toBeInTheDocument());
    chooseOption(shownMenu(), '2.1.235');
    const reads = list.mock.calls.length;
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(list.mock.calls.length).toBeGreaterThan(reads);
    expect(
      screen.getByRole('dialog', { name: 'Change Claude Code to 2.1.235?' }),
    ).toBeInTheDocument();
  });

  it('drops a read that started before a version was saved', async () => {
    vi.useFakeTimers();
    render(<AdminAgentsPage />);
    await vi.waitFor(() => expect(shownMenu()).toBeInTheDocument());
    const poll = deferred<AgentRunnerHostPool>();
    list.mockReturnValueOnce(poll.promise);
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    setVersion.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.235' } }));
    chooseOption(shownMenu(), '2.1.235');
    confirm('Change version');
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await act(async () => poll.resolve(pool()));
    expect(shownMenu()).toHaveTextContent('2.1.235');
  });

  it('shows nothing and stops once admin access is gone', async () => {
    vi.useFakeTimers();
    render(<AdminAgentsPage />);
    await vi.waitFor(() => expect(shownMenu()).toBeInTheDocument());
    list.mockRejectedValue(new APIError('FORBIDDEN', 'Forbidden', 403));
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    const reads = list.mock.calls.length;
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(list).toHaveBeenCalledTimes(reads);
  });

  it('takes no answer to a save of a page that has closed', async () => {
    const save = deferred<AgentRunnerHostPool>();
    setVersion.mockReturnValueOnce(save.promise);
    const view = render(<AdminAgentsPage />);
    chooseOption(await menu(), '2.1.235');
    confirm('Change version');
    view.unmount();
    render(<AdminAgentsPage />);
    expect(await menu()).toHaveTextContent(/^Default/);
    await act(async () => save.resolve(pool({ runtime_versions: { 'claude-code': '2.1.235' } })));
    expect(shownMenu()).toHaveTextContent(/^Default/);
    expect(screen.queryByText(/tasks use/)).not.toBeInTheDocument();
  });
});
