// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentRunnerHosts, setAgentRuntimeVersion } from '@/lib/api/admin';
import {
  getRuntimeUpgrades,
  getRuntimeVersions,
  requestRuntimeUpgrade,
} from '@/lib/api/adminRuntimeUpgrades';
import { chooseOption, openSelect, optionNames } from '@/components/ui/__tests__/select';
import { pool, runtimeUpgrade, server, upgradeProgress, upgrades } from './agentsTestFixtures';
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
const listUpdates = vi.mocked(getRuntimeUpgrades);
const releases = vi.mocked(getRuntimeVersions);
const startUpdate = vi.mocked(requestRuntimeUpgrade);

const menu = (agent = 'Claude Code') =>
  screen.findByRole('combobox', { name: `${agent} version for new tasks` });
const confirm = (name: string) =>
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));

/** The (i) stands in its own column, and under the menu on a phone. */
function openNotes(agent: string) {
  const name = `About the newest ${agent}`;
  const [narrow, wide, ...more] = screen.getAllByRole('button', { name });
  expect([narrow, wide, more]).toEqual([expect.anything(), expect.anything(), []]);
  fireEvent.click(wide);
  return screen.getByRole('dialog', { name });
}

const downloading = (progress: number) =>
  runtimeUpgrade({ update_available: false, upgrade: upgradeProgress({ progress }) });
const updated = (previous: string | null) =>
  runtimeUpgrade({
    current_version: '2.1.300',
    update_available: false,
    upgrade: upgradeProgress({
      state: 'updated',
      progress: 100,
      previous_version: previous,
      activated_at: '2026-10-15T00:05:00Z',
    }),
  });

beforeEach(() => {
  list.mockReset().mockResolvedValue(pool());
  setVersion.mockReset();
  startUpdate.mockReset();
  listUpdates.mockReset().mockResolvedValue(upgrades([]));
  releases.mockReset().mockImplementation(async (runtime) => ({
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
});

describe('an update', () => {
  it('asks first, then shows the dinosaur while the servers download it', async () => {
    listUpdates.mockResolvedValue(upgrades([runtimeUpgrade()]));
    startUpdate.mockResolvedValue(upgrades([downloading(5)]));
    render(<AdminAgentsPage />);
    const button = await screen.findByRole('button', { name: 'Update Claude Code to 2.1.300' });
    act(() => button.focus());
    fireEvent.click(button);
    expect(
      screen.getByRole('dialog', { name: 'Update Claude Code to 2.1.300?' }),
    ).toHaveTextContent(
      'Now: Default (2.1.220). New: 2.1.300.1 server downloads and checks 2.1.300 first. New tasks switch once every online server has it.',
    );
    expect(startUpdate).not.toHaveBeenCalled();
    listUpdates.mockResolvedValue(upgrades([downloading(5)]));
    confirm('Update');
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.300'));
    const [bar] = await screen.findAllByRole('progressbar', {
      name: 'Installing Claude Code 2.1.300',
    });
    expect(bar).toHaveAttribute('aria-valuenow', '5');
    expect(screen.getAllByText('Installing 2.1.300 on 1 server')).not.toHaveLength(0);
    expect(button).not.toBeInTheDocument();
    // Update has gone, so the focus goes to the agent's menu.
    await waitFor(async () => expect(await menu()).toHaveFocus());
  });

  it('leaves the list of the servers and the newest version, with its (i), beside the progress', async () => {
    listUpdates.mockResolvedValue(upgrades([downloading(40)]));
    releases.mockImplementation(async (runtime) => ({
      runtime,
      versions: [],
      deprecated: 'please use another package',
      error: null,
    }));
    render(<AdminAgentsPage />);
    await screen.findAllByRole('progressbar');
    expect(
      await screen.findAllByRole('button', { name: 'About the newest Claude Code' }),
    ).toHaveLength(2);
    const lists = screen.getAllByRole('button', { name: /^Claude Code on servers: 1 of 1 online/ });
    // Under the name on a phone, and in the column of the servers elsewhere.
    expect(lists).toHaveLength(2);
    for (const button of lists) {
      fireEvent.click(button);
      const dialog = screen.getByRole('dialog', { name: 'Claude Code on servers' });
      expect(within(dialog).getByRole('rowheader', { name: 'runner-a' })).toBeInTheDocument();
      fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
      await waitFor(() => expect(dialog).not.toBeInTheDocument());
    }
  });

  it('says that it waits while no server is online, not how far it is', async () => {
    list.mockResolvedValue(pool({ hosts: [server('runner-a', { status: 'offline' })] }));
    listUpdates.mockResolvedValue(upgrades([downloading(0)]));
    render(<AdminAgentsPage />);
    expect(
      await screen.findByText('Installing 2.1.300 waits for a server to come online.'),
    ).toBeInTheDocument();
    expect(screen.getByText('2.1.300 waits for a server')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.queryByText('0%')).not.toBeInTheDocument();
  });

  it('has no version to go back to when it only downloaded the saved one again', async () => {
    list.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.300' } }));
    listUpdates.mockResolvedValue(upgrades([updated('2.1.300')]));
    render(<AdminAgentsPage />);
    await menu();
    expect(screen.queryByRole('button', { name: /^Go back/ })).not.toBeInTheDocument();
  });

  it('follows the download, then reads the versions again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    listUpdates.mockResolvedValue(upgrades([downloading(40)]));
    render(<AdminAgentsPage />);
    expect((await screen.findAllByRole('progressbar'))[0]).toHaveAttribute('aria-valuenow', '40');
    const reads = list.mock.calls.length;
    listUpdates.mockResolvedValue(upgrades([updated('2.1.220')]));
    list.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.300' } }));
    await act(async () => vi.advanceTimersByTimeAsync(3_100));
    await waitFor(async () => expect(await menu()).toHaveTextContent('2.1.300'));
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(list.mock.calls.length).toBeGreaterThan(reads);
    expect(
      screen.getByRole('button', { name: 'Go back to 2.1.220 for Claude Code' }),
    ).toBeInTheDocument();
  });

  it.each([
    ['2.1.235', 'Go back to 2.1.235 for Claude Code', 'New Claude Code tasks use 2.1.235.'],
    [
      null,
      'Go back to the default for Claude Code',
      'New Claude Code tasks use each server’s default version.',
    ],
  ])('goes back to the version before it (%s)', async (previous, button, told) => {
    list.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.300' } }));
    listUpdates.mockResolvedValue(upgrades([updated(previous)]));
    setVersion.mockResolvedValue(pool());
    render(<AdminAgentsPage />);
    fireEvent.click(await screen.findByRole('button', { name: button }));
    confirm('Go back');
    await waitFor(() => expect(setVersion).toHaveBeenCalledWith('claude-code', previous));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(told));
    expect(startUpdate).not.toHaveBeenCalled();
  });

  it('is stopped by another version, which the dialog says', async () => {
    listUpdates.mockResolvedValue(upgrades([downloading(40)]));
    render(<AdminAgentsPage />);
    const select = await menu();
    await screen.findAllByRole('progressbar');
    chooseOption(select, '2.1.235');
    expect(screen.getByRole('dialog')).toHaveTextContent('This stops the installation of 2.1.300.');
  });

  it('that failed says on which server, and is tried again', async () => {
    listUpdates.mockResolvedValue(
      upgrades([
        runtimeUpgrade({
          update_available: false,
          upgrade: upgradeProgress({
            state: 'failed',
            error: 'runner-a: npm could not download claude-code 2.1.300',
          }),
        }),
      ]),
    );
    startUpdate.mockResolvedValue(upgrades([downloading(5)]));
    render(<AdminAgentsPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Updating to 2.1.300 failed; new tasks still use 2.1.220. runner-a: npm could not download',
    );
    // It never switched, so there is nothing to go back to.
    expect(screen.queryByRole('button', { name: /^Go back/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry Claude Code 2.1.300' }));
    confirm('Update');
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.300'));
    expect((await screen.findAllByRole('progressbar')).length).toBeGreaterThan(0);
  });

  it('that failed after the switch can also be taken back', async () => {
    listUpdates.mockResolvedValue(
      upgrades([
        runtimeUpgrade({
          upgrade: upgradeProgress({
            state: 'failed',
            previous_version: '2.1.235',
            activated_at: '2026-10-15T00:05:00Z',
          }),
        }),
      ]),
    );
    render(<AdminAgentsPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Updating to 2\.1\.300 failed\.$/);
    expect(
      screen.getByRole('button', { name: 'Go back to 2.1.235 for Claude Code' }),
    ).toBeInTheDocument();
  });

  it('waits for every online server to use the saved registry, which the page says', async () => {
    listUpdates.mockResolvedValue(upgrades([runtimeUpgrade()], ['runner-a']));
    releases.mockImplementation(async (runtime) => ({
      runtime,
      versions: ['2.1.300'],
      deprecated: null,
      error: null,
    }));
    render(<AdminAgentsPage />);
    expect(
      await screen.findByText(
        'Updates wait until every online server uses the saved agent package registry. Not yet: runner-a.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Update Claude Code to 2.1.300' })).toBeDisabled();

    const select = await menu();
    await waitFor(() => expect(optionNames(select)).toContain('2.1.300'));
    chooseOption(select, '2.1.300');
    const question = screen.getByRole('dialog');
    expect(question).toHaveTextContent('Not yet: runner-a.');
    const change = within(question).getByRole('button', { name: 'Change version' });
    expect(change).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(change);
    expect(startUpdate).not.toHaveBeenCalled();
  });
});

describe('any release on npm', () => {
  it('is listed after what the servers hold, and downloaded before new tasks switch', async () => {
    listUpdates.mockResolvedValue(upgrades([runtimeUpgrade()]));
    releases.mockImplementation(async (runtime) => ({
      runtime,
      versions: ['2.1.300', '2.1.250', '2.1.235', '2.1.220'],
      deprecated: null,
      error: null,
    }));
    startUpdate.mockResolvedValue(upgrades([downloading(5)]));
    render(<AdminAgentsPage />);
    const select = await menu();
    await waitFor(() => expect(optionNames(select)).toContain('2.1.250'));
    const groups = within(openSelect(select)).getAllByRole('group');
    expect(
      groups.map(
        (group) => document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent,
      ),
    ).toEqual(['On servers', 'Download from npm']);
    expect(
      within(groups[1])
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['2.1.300', '2.1.250']);

    chooseOption(select, '2.1.250');
    expect(screen.getByRole('dialog')).toHaveTextContent(
      '1 server downloads and checks 2.1.250 first. New tasks switch once every online server has it.',
    );
    confirm('Change version');
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.250'));
    expect(setVersion).not.toHaveBeenCalled();
    expect((await screen.findAllByRole('progressbar')).length).toBeGreaterThan(0);
  });

  it('that some servers could not download is said, and tried again', async () => {
    const available = { 'claude-code': ['2.1.220'] };
    list.mockResolvedValue(
      pool({
        hosts: [server('runner-a'), server('runner-b', { runtime_versions_available: available })],
        runtime_versions: { 'claude-code': '2.1.235' },
      }),
    );
    listUpdates.mockResolvedValue(
      upgrades([
        runtimeUpgrade({
          current_version: '2.1.235',
          upgrade: upgradeProgress({
            version: '2.1.235',
            state: 'failed',
            error: 'runner-b: npm could not download claude-code 2.1.235',
            activated_at: '2026-10-15T00:05:00Z',
            kind: 'selection',
          }),
        }),
      ]),
    );
    startUpdate.mockResolvedValue(upgrades([runtimeUpgrade({ current_version: '2.1.235' })]));
    render(<AdminAgentsPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Some servers could not download 2.1.235; they start new tasks on their own default. ' +
        'runner-b: npm could not download',
    );
    // A chosen version is not an update.
    expect(screen.queryByRole('button', { name: /^Go back/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry Claude Code 2.1.235' }));
    const question = screen.getByRole('dialog', { name: 'Download Claude Code 2.1.235 again?' });
    expect(question).toHaveTextContent(
      'New tasks already use 2.1.235 on every server that has it.' +
        'Not on runner-b: new tasks there use 2.1.220.' +
        'The servers that do not have it download it again.',
    );
    expect(question).not.toHaveTextContent(/switch|Now:/);
    confirm('Download again');
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.235'));
  });
});

it('says beside the newest version why it is unknown, and what npm says of the package', async () => {
  list.mockResolvedValue(
    pool({
      hosts: [
        server('runner-a', {
          runtime_versions: { pi: '0.73.1', codex: '0.145.0', kilo: '7.4.11', opencode: '1.5.0' },
          runtime_versions_available: {
            pi: ['0.73.1'],
            codex: ['0.145.0'],
            kilo: ['7.4.11'],
            opencode: ['1.5.0'],
          },
        }),
      ],
    }),
  );
  listUpdates.mockResolvedValue(
    upgrades([
      runtimeUpgrade({
        runtime: 'codex',
        current_version: '0.145.0',
        latest_version: null,
        latest_error: 'could not reach the npm registry: ConnectError',
        update_available: false,
      }),
      runtimeUpgrade({
        runtime: 'pi',
        current_version: '0.73.1',
        latest_version: '0.73.1',
        update_available: false,
      }),
      runtimeUpgrade({
        runtime: 'opencode',
        current_version: '1.5.0',
        latest_version: '1.5.0',
        update_available: false,
      }),
    ]),
  );
  releases.mockImplementation(async (runtime) => ({
    runtime,
    versions: [],
    deprecated: runtime === 'pi' ? 'please use another package' : null,
    error: runtime === 'opencode' ? 'npm answered 503' : null,
  }));
  render(<AdminAgentsPage />);
  await screen.findAllByRole('button', { name: 'About the newest pi' });
  const rows = screen.getAllByRole('row').slice(1);
  expect(rows.map((row) => within(row).getByRole('rowheader').textContent)).toEqual([
    expect.stringMatching(/^Codex/),
    expect.stringMatching(/^pi/),
    expect.stringMatching(/^OpenCode/),
    expect.stringMatching(/^Kilo Code/),
  ]);
  expect(rows[0]).toHaveTextContent('Not known');
  expect(openNotes('Codex')).toHaveTextContent(
    'Could not check for a newer version: could not reach the npm registry: ConnectError',
  );
  expect(openNotes('pi')).toHaveTextContent(
    'npm marks this package deprecated: please use another package',
  );
  expect(openNotes('OpenCode')).toHaveTextContent('Could not list npm releases: npm answered 503');
  // It only comes with the sandbox image.
  expect(rows[3]).toHaveTextContent('Not checked');
  expect(screen.queryByRole('button', { name: /^Update/ })).not.toBeInTheDocument();
});

describe('a vendor’s release that no image carries', () => {
  const MUSE = '1.4.25-R9361.1';
  const muse = (over = {}) =>
    runtimeUpgrade({
      runtime: 'muse',
      current_version: null,
      latest_version: MUSE,
      source: 'release',
      publisher: 'Meta',
      ...over,
    });
  beforeEach(() => {
    releases.mockImplementation(async (runtime) => ({
      runtime,
      versions: runtime === 'muse' ? [MUSE] : [],
      deprecated: null,
      error: null,
    }));
  });

  it('is offered before any server holds it, and does not wait for the package registry', async () => {
    listUpdates.mockResolvedValue(upgrades([muse()], ['runner-a']));
    startUpdate.mockResolvedValue(upgrades([muse()]));
    render(<AdminAgentsPage />);
    const select = await menu('Muse Code');
    expect(select).toHaveTextContent('Not installed');
    await waitFor(() => expect(optionNames(select)).toEqual(['Not installed', MUSE]));
    expect(within(openSelect(select)).getByRole('group')).toHaveAccessibleName(
      'Download from Meta',
    );
    fireEvent.click(screen.getByRole('button', { name: `Install Muse Code ${MUSE}` }));
    expect(screen.getByRole('dialog', { name: `Install Muse Code ${MUSE}?` })).toHaveTextContent(
      'New tasks can then run Muse Code.',
    );
    confirm('Install');
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('muse', MUSE));
  });

  it('names the servers that cannot run it yet', async () => {
    const available = { 'claude-code': ['2.1.220'] };
    list.mockResolvedValue(
      pool({
        hosts: [
          server('runner-a', { runtime_versions_available: { ...available, muse: [MUSE] } }),
          server('runner-b', { runtime_versions_available: available }),
        ],
        runtime_versions: { muse: MUSE },
      }),
    );
    listUpdates.mockResolvedValue(
      upgrades([muse({ current_version: MUSE, update_available: false })]),
    );
    render(<AdminAgentsPage />);
    expect(
      await screen.findByText(
        'Not yet on runner-b: new tasks there cannot run it until it downloads.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Install/ })).not.toBeInTheDocument();
    fireEvent.click(
      screen.getAllByRole('button', { name: 'Muse Code on servers: 1 of 2 online' })[0],
    );
    expect(
      within(screen.getByRole('dialog')).getByRole('row', { name: `runner-a None ${MUSE}` }),
    ).toBeInTheDocument();
  });

  it('says that new tasks cannot run a saved version no server holds', async () => {
    list.mockResolvedValue(pool({ runtime_versions: { muse: MUSE } }));
    listUpdates.mockResolvedValue(
      upgrades([muse({ current_version: MUSE, update_available: false })]),
    );
    render(<AdminAgentsPage />);
    expect(
      await screen.findByText(
        'No server holds the saved version. New tasks cannot run it until it downloads again.',
      ),
    ).toBeInTheDocument();
  });
});
