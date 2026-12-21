// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSyncExternalStore } from 'react';

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';
import { getAgentRunnerHosts, setAgentHostSettings, setAgentRuntimeVersion } from '@/lib/api/admin';
import { getRuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';
import { chooseOption } from '@/components/ui/__tests__/select';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

import AdminSettingsPage from './page';
import { applicationSnapshot } from './settingsTestFixtures';

// The Sandbox and Agent versions tabs share one banner. Reads and saves both
// reported there, and its Retry only read the settings again: a refused save
// was offered a retry of a read that had not failed.

const search = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  return {
    value: '',
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    read: () => search.value,
    set(next: string) {
      search.value = next;
      for (const listener of listeners) listener();
    },
  };
});
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(useSyncExternalStore(search.subscribe, search.read)),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        id: 'admin-a',
        role: 'free',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));
vi.mock('@/lib/api/admin', () => ({
  getAgentRunnerHosts: vi.fn(),
  setAgentHostSettings: vi.fn(),
  setAgentRuntimeVersion: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/adminArchiveSettings', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminArchiveSettings')>()),
  getSandboxArchiveSettings: vi.fn(async () => null),
  updateSandboxArchiveSettings: vi.fn(),
}));
vi.mock('@/lib/api/adminRuntimeUpgrades', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminRuntimeUpgrades')>()),
  getRuntimeUpgrades: vi.fn(async () => ({ runtimes: [], registry_waiting_on: [] })),
  getRuntimeVersions: vi.fn(),
}));

const list = vi.mocked(getAgentRunnerHosts);
const setLimit = vi.mocked(setAgentHostSettings);

function host(over: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return {
    host: 'runner-a',
    status: 'online',
    enrolled: true,
    active: false,
    sandbox_runtime: 'io.containerd.kata.v2',
    labels: {},
    capabilities: [],
    runtime_versions: {},
    runtime_versions_available: {},
    settings_desired: {},
    settings_applied: {},
    settings_local: {},
    sandbox_archive_settings_applied_revision: 1,
    ...over,
  } as AgentRunnerHost;
}

function pool(): AgentRunnerHostPool {
  return {
    hosts: [host()],
    active_host: null,
    runtime_versions: {},
    execution_profile: 'untrusted-kata-v1',
    observed_at: '2026-10-08T00:00:00Z',
    host_settings: {},
    host_setting_definitions: [
      {
        key: 'sandbox_disk_mib',
        env: 'AGENT_SANDBOX_DISK_MIB',
        label: 'Container disk',
        description: 'Disk quota for new sandboxes. Zero disables the per-container quota.',
        unit: 'MiB',
        default: 0,
        minimum: 0,
        maximum: 16777216,
        scope: 'runner',
      },
      {
        key: 'sandbox_memory_mib',
        env: 'AGENT_SANDBOX_MEMORY_MIB',
        label: 'Container memory',
        description: 'Memory limit for new sandboxes.',
        unit: 'MiB',
        default: 4096,
        minimum: 256,
        maximum: 16777216,
        scope: 'runner',
      },
      {
        key: 'terminal_max_sessions',
        env: 'AGENT_TERMINAL_MAX_SESSIONS',
        label: 'Terminals per server',
        description: 'How many terminals one server may hold open at once.',
        unit: 'count',
        default: 64,
        minimum: 1,
        maximum: 4096,
        scope: 'sandbox_manager',
      },
    ],
  };
}

/** A pool whose server has a newer Claude Code than the one it runs by default. */
function versionsPool(): AgentRunnerHostPool {
  return {
    ...pool(),
    hosts: [
      host({
        runtime_versions: { 'claude-code': '2.1.220' },
        runtime_versions_available: { 'claude-code': ['2.1.220', '2.1.235'] },
      }),
    ],
  };
}

function submit(control: HTMLElement) {
  fireEvent.submit(control.closest('form')!);
  const review = screen.queryByRole('dialog', { name: 'Review changes' });
  const apply = review && within(review).queryByRole('button', { name: 'Apply changes' });
  if (apply) fireEvent.click(apply);
}

function openSandbox() {
  render(<AdminSettingsPage />);
  fireEvent.click(screen.getByRole('tab', { name: 'Sandbox' }));
}

const REFUSED = 'Container disk is above what a server allows.';

/**
 * Save a Container disk, which the server refuses, and wait for its answer in
 * the review. Back to editing then leaves the tab to say why.
 */
async function refuseSave() {
  setLimit.mockRejectedValueOnce(new APIError('invalid_setting', REFUSED, 422));
  await screen.findByLabelText('Container disk');
  fireEvent.click(screen.getByRole('button', { name: 'Edit Session resources' }));
  const input = screen.getByLabelText('Container disk for all servers');
  fireEvent.change(input, { target: { value: '0' } });
  submit(input);
  const review = screen.getByRole('dialog', { name: 'Review changes' });
  await within(review).findByText(REFUSED);
  fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
  return input;
}

const VERSION_SAVED =
  'New Claude Code sandboxes use 2.1.235. Existing sessions keep their version.';

/** On Agent versions, have new Claude Code sandboxes use 2.1.235, and wait for the answer. */
async function saveClaudeCodeVersion() {
  vi.mocked(setAgentRuntimeVersion).mockResolvedValue(versionsPool());
  fireEvent.click(screen.getByRole('tab', { name: 'Agent versions' }));
  const select = await screen.findByLabelText('Claude Code');
  chooseOption(select, '2.1.235');
  submit(select);
  await waitFor(() =>
    expect(setAgentRuntimeVersion).toHaveBeenCalledWith('claude-code', '2.1.235'),
  );
}

/** Watch for the page's 30-second reads; what this returns runs them now. */
function watchReads() {
  const timers = vi.spyOn(globalThis, 'setInterval');
  return async function readAgain() {
    const reads = list.mock.calls.length;
    const polls = timers.mock.calls.filter(([, ms]) => ms === 30_000);
    await act(async () => polls.forEach(([run]) => (run as () => void)()));
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(reads));
  };
}

beforeEach(() => {
  window.history.replaceState(null, '', '/admin/settings');
  search.value = '';
  // The page keeps its tab in the URL, which the mocked search params follow.
  const replace = window.history.replaceState.bind(window.history);
  vi.spyOn(window.history, 'replaceState').mockImplementation((data, unused, url) => {
    replace(data, unused, url);
    search.set(window.location.search);
  });
  vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
  list.mockReset().mockResolvedValue(pool());
  setLimit.mockReset();
  // Module mocks keep what a test gave them: restoreAllMocks only restores spies.
  vi.mocked(setAgentRuntimeVersion).mockReset();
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
  vi.restoreAllMocks();
});

describe('a refused Sandbox save', () => {
  it('says why without offering a Retry that only reads again, and keeps through reads', async () => {
    const readAgain = watchReads();
    openSandbox();
    await refuseSave();

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent(REFUSED);
    expect(within(alert).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();

    // The page reads again every 30 seconds; a read does not answer the save.
    await readAgain();
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);
    // A read that fails offers Retry beside the refusal, not in its place,
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    await readAgain();
    const retry = await screen.findByRole('button', { name: 'Retry' });
    expect(retry.closest('[role="alert"]')).toHaveTextContent('Service unavailable');
    expect(screen.getAllByRole('alert').map(({ textContent }) => textContent)).toContain(REFUSED);
    // and the read after it, which succeeds, takes only its own banner away.
    await readAgain();
    await waitFor(() => expect(retry).not.toBeInTheDocument());
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);
  });

  it('shows only on the tab whose save it answered, until the next save', async () => {
    openSandbox();
    const input = await refuseSave();
    // Agent versions shares the place where the page says why, but not this save.
    fireEvent.click(screen.getByRole('tab', { name: 'Agent versions' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Sandbox' }));
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);

    // The next save answers it.
    setLimit.mockResolvedValueOnce(pool());
    submit(input);
    await waitFor(() => expect(setLimit).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('stays through a save of another section on its tab', async () => {
    openSandbox();
    const disk = await refuseSave();

    setLimit.mockResolvedValueOnce(pool());
    fireEvent.click(screen.getByText('Advanced'));
    fireEvent.click(screen.getByRole('button', { name: 'Edit Terminal and storage limits' }));
    const terminals = screen.getByLabelText('Terminals per server for all servers');
    fireEvent.change(terminals, { target: { value: '128' } });
    submit(terminals);
    await waitFor(() => expect(setLimit).toHaveBeenLastCalledWith({ terminal_max_sessions: 128 }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    // Container disk still holds the value the server refused, and the tab still says why.
    expect(disk).toHaveValue(0);
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);

    // Its own next save answers it.
    setLimit.mockResolvedValueOnce(pool());
    submit(disk);
    await waitFor(() => expect(setLimit).toHaveBeenLastCalledWith({ sandbox_disk_mib: 0 }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('goes when Cancel discards the draft it answered, not when another section is cancelled', async () => {
    openSandbox();
    await refuseSave();

    fireEvent.click(screen.getByText('Advanced'));
    fireEvent.click(screen.getByRole('button', { name: 'Edit Terminal and storage limits' }));
    fireEvent.click(
      screen.getByRole('button', { name: 'Cancel editing Terminal and storage limits' }),
    );
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);

    fireEvent.click(screen.getByRole('button', { name: 'Cancel editing Session resources' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(setLimit).toHaveBeenCalledOnce();
  });

  it('is not said beside the notice of a save on Agent versions, which that tab keeps', async () => {
    list.mockReset().mockResolvedValue(versionsPool());
    openSandbox();
    await refuseSave();

    await saveClaudeCodeVersion();
    expect(setAgentRuntimeVersion).toHaveBeenCalledOnce();
    expect(await screen.findByRole('status')).toHaveTextContent(VERSION_SAVED);
    fireEvent.click(screen.getByRole('tab', { name: 'Sandbox' }));
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Agent versions' }));
    expect(screen.getByRole('status')).toHaveTextContent(VERSION_SAVED);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('still offers Retry when reading the settings failed', async () => {
    list.mockReset().mockRejectedValueOnce(new Error('Service unavailable'));
    list.mockResolvedValue(pool());
    openSandbox();
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Service unavailable');
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });
});
