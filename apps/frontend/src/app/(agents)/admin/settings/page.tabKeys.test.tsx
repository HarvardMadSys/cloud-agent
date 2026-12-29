// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import AdminSettingsPage from './page';
import { applicationSnapshot } from './settingsTestFixtures';
import { followAddressBar } from '../searchParamsTestFixtures';

const redirect = vi.hoisted(() =>
  vi.fn((to: string) => {
    throw new Error(`To ${to}`);
  }),
);
vi.mock('next/navigation', async () => ({
  ...(await import('../searchParamsTestFixtures')).navigationMock(),
  redirect,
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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
  followAddressBar();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

const tabKey = () => new URLSearchParams(window.location.search).get('tab');

describe('settings tab keys', () => {
  it('leads back to Add server where it was opened from there', async () => {
    window.history.replaceState(null, '', '/admin/settings?tab=sandbox&from=add-server');
    render(<AdminSettingsPage />);
    expect(await screen.findByRole('link', { name: 'Back to Add server' })).toHaveAttribute(
      'href',
      '/admin/servers/add',
    );
    cleanup();
    window.history.replaceState(null, '', '/admin/settings?tab=sandbox');
    render(<AdminSettingsPage />);
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeVisible();
    expect(screen.queryByRole('link', { name: /^Back/ })).not.toBeInTheDocument();
  });

  it('leads a link that adds an account to the page that has its form', () => {
    window.history.replaceState(null, '', '/admin/settings?tab=compute&add=cloud%26lab#accounts');
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    expect(() => render(<AdminSettingsPage />)).toThrow(
      'To /admin/settings/servers/cloud-accounts?add=cloud%26lab',
    );
  });

  it('gives every tab one lower-case key, which the address bar carries', async () => {
    window.history.replaceState(null, '', '/admin/settings');
    render(<AdminSettingsPage />);
    // Only the settings read bring this tab: Accounts is there before they answer.
    await screen.findByRole('tab', { name: 'Future / category ✓' });
    const keys = Object.fromEntries(
      screen
        .getAllByRole('tab')
        .map((tab) => [tab.textContent, tab.id.replace('admin-settings-tab-', '')]),
    );
    expect(keys).toEqual({
      General: 'general',
      Accounts: 'accounts',
      Compute: 'compute',
      Sandbox: 'sandbox',
      'Agent versions': 'versions',
      'Admin tokens': 'admin-tokens',
      'Future / category ✓': 'future-category',
    });
    // Compute reads more from the server when it opens.
    for (const name of ['Accounts', 'Future / category ✓', 'Sandbox', 'General']) {
      fireEvent.click(screen.getByRole('tab', { name }));
      expect(tabKey()).toBe(keys[name]);
    }
  });

  describe('a category named like the placeholder tab', () => {
    const definition = (key: string, category: string) => ({
      key,
      label: category,
      description: `A setting in ${category}.`,
      category,
      kind: 'integer' as const,
      default: 1,
      secret: false,
    });
    beforeEach(() => {
      const snapshot = applicationSnapshot();
      vi.mocked(getAgentAdminSettings).mockResolvedValue({
        ...snapshot,
        definitions: [
          ...snapshot.definitions,
          definition('future.application', 'Application'),
          definition('future.logs', 'Application logs'),
        ],
        values: { ...snapshot.values, 'future.application': 1, 'future.logs': 1 },
      });
    });

    const loaded = () => screen.findByRole('tab', { name: 'Application logs' });

    it('stays open when its tab is clicked', async () => {
      window.history.replaceState(null, '', '/admin/settings');
      render(<AdminSettingsPage />);
      await loaded();
      for (const [name, key] of [
        ['Application', 'application-category'],
        ['Application logs', 'application-logs'],
      ]) {
        fireEvent.click(screen.getByRole('tab', { name }));
        expect(tabKey()).toBe(key);
        expect(screen.getByRole('tab', { name })).toHaveAttribute('aria-selected', 'true');
        expect(screen.getByRole('tabpanel', { name })).toBeVisible();
      }
    });

    it.each([
      ['application-logs', 'Application logs'],
      ['application-category', 'Application'],
    ])('opens from a link with %s', async (link, name) => {
      window.history.replaceState(null, '', `/admin/settings?tab=${link}`);
      render(<AdminSettingsPage />);
      await loaded();
      expect(tabKey()).toBe(link);
      expect(screen.getByRole('tab', { name })).toHaveAttribute('aria-selected', 'true');
      expect(screen.getByRole('tabpanel', { name })).toBeVisible();
    });
  });

  it('leaves a link to a tab that does not exist as it is, and opens the first tab', async () => {
    window.history.replaceState(null, '', '/admin/settings?tab=application-Missing');
    render(<AdminSettingsPage />);
    expect(await screen.findByRole('tab', { name: 'General' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(tabKey()).toBe('application-Missing');
  });
});
