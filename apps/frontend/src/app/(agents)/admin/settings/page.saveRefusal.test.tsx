// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSyncExternalStore } from 'react';

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';
import { getAgentRunnerHosts, setAgentHostSettings } from '@/lib/api/admin';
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
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('a refused Sandbox save', () => {
  it('says why without offering a Retry that only reads again, and keeps through a read', async () => {
    setLimit.mockRejectedValueOnce(
      new APIError('invalid_setting', 'Container disk is above what a server allows.', 422),
    );
    const timers = vi.spyOn(globalThis, 'setInterval');
    openSandbox();
    const input = await screen.findByLabelText('Container disk for all servers');
    fireEvent.change(input, { target: { value: '0' } });
    submit(input);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Container disk is above what a server allows.');
    expect(within(alert).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();

    // The page reads again every 30 seconds; a read does not answer the save.
    const polls = timers.mock.calls.filter(([, ms]) => ms === 30_000);
    const reads = list.mock.calls.length;
    await act(async () => polls.forEach(([run]) => (run as () => void)()));
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(reads));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Container disk is above what a server allows.',
    );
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
