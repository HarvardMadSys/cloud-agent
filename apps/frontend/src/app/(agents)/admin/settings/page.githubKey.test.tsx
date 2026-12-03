// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useSyncExternalStore } from 'react';

import { getAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';
import AdminSettingsPage from './page';
import { applicationSnapshot } from './settingsTestFixtures';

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
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => ({
    hosts: [],
    host_setting_definitions: [],
    runtime_versions: {},
    host_settings: {},
  })),
}));
vi.mock('@/lib/api/adminArchiveSettings', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminArchiveSettings')>()),
  getSandboxArchiveSettings: vi.fn(async () => null),
}));
vi.mock('@/lib/api/adminRuntimeUpgrades', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminRuntimeUpgrades')>()),
  getRuntimeUpgrades: vi.fn(async () => ({ runtimes: [] })),
}));

function snapshot(): AgentAdminSettings {
  const base = applicationSnapshot();
  return applicationSnapshot({
    definitions: [
      ...base.definitions,
      {
        key: 'github_app_private_key',
        label: 'GitHub App private key',
        description: 'PEM private key.',
        category: 'Source control',
        kind: 'string',
        default: '',
        secret: true,
      },
    ],
    values: { ...base.values, github_app_private_key: null },
    secret_configured: { github_app_private_key: true },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getAgentAdminSettings).mockResolvedValue(snapshot());
  search.value = '';
  const replace = window.history.replaceState.bind(window.history);
  vi.spyOn(window.history, 'replaceState').mockImplementation((data, unused, url) => {
    replace(data, unused, url);
    search.set(window.location.search);
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

it('describes the saved GitHub key without claiming all processes have applied it', async () => {
  window.history.replaceState(null, '', '/admin/settings?tab=application-Source%20control');
  render(<AdminSettingsPage />);
  expect(
    await screen.findByText(/A saved key is configured and takes precedence.*when applied/),
  ).toBeVisible();
  expect(screen.queryByText(/mounted key file is not read/)).not.toBeInTheDocument();
});
