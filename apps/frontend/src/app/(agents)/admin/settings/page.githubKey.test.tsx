// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';
import { openAbout } from '../aboutTestFixtures';
import AdminSettingsPage from './page';
import { applicationSnapshot } from './settingsTestFixtures';
import { followAddressBar } from '../searchParamsTestFixtures';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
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
  followAddressBar();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

it('describes the saved GitHub key without claiming all processes have applied it', async () => {
  window.history.replaceState(null, '', '/admin/settings?tab=integrations');
  render(<AdminSettingsPage />);
  await screen.findByText('GitHub App private key');
  expect(openAbout('GitHub App private key')).toHaveTextContent(
    'The saved key takes precedence over a mounted one.',
  );
  expect(screen.queryByText(/mounted key file is not read/)).not.toBeInTheDocument();
});
