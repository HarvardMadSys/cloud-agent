// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSyncExternalStore } from 'react';

import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import AdminSettingsPage from './page';
import { applicationSnapshot } from './settingsTestFixtures';

// Each settings tab has one lower-case key in the address bar, and a link made
// with a key from before keeps opening the tab it named.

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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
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

const tabKey = () => new URLSearchParams(window.location.search).get('tab');

describe('settings tab keys', () => {
  it('gives every tab one lower-case key, which the address bar carries', async () => {
    window.history.replaceState(null, '', '/admin/settings');
    render(<AdminSettingsPage />);
    await screen.findByRole('tab', { name: 'Accounts' });
    const keys = Object.fromEntries(
      screen
        .getAllByRole('tab')
        .map((tab) => [tab.textContent, tab.id.replace('admin-settings-tab-', '')]),
    );
    expect(keys).toEqual({
      General: 'general',
      Accounts: 'accounts',
      Models: 'models',
      Compute: 'compute',
      Sandbox: 'sandbox',
      'Agent versions': 'versions',
      'Admin tokens': 'admin-tokens',
      'Future / category ✓': 'future-category',
    });
    // Compute and Models read more from the server when they open, so they are left out.
    for (const name of ['Accounts', 'Future / category ✓', 'Sandbox', 'General']) {
      fireEvent.click(screen.getByRole('tab', { name }));
      expect(tabKey()).toBe(keys[name]);
    }
  });

  it.each([
    ['application-Accounts', 'Accounts', 'accounts'],
    ['application-Future%20%2F%20category%20%E2%9C%93', 'Future / category ✓', 'future-category'],
    ['application-Future / category ✓', 'Future / category ✓', 'future-category'],
  ])(
    'opens the tab an earlier link named with %s, and then gives its key now',
    async (earlier, name, key) => {
      window.history.replaceState(
        null,
        '',
        `/admin/settings?context=keep&tab=${encodeURIComponent(earlier)}#details`,
      );
      render(<AdminSettingsPage />);
      expect(await screen.findByRole('tab', { name })).toHaveAttribute('aria-selected', 'true');
      expect(screen.getByRole('tabpanel', { name })).toBeVisible();
      await waitFor(() => expect(tabKey()).toBe(key));
      expect(new URLSearchParams(window.location.search).get('context')).toBe('keep');
      expect(window.location.hash).toBe('#details');
    },
  );

  describe('a category whose key begins like an earlier link', () => {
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

    // Until the categories load, a placeholder tab is named Application too.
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
      ['application-logs', 'Application logs', 'application-logs'],
      ['application-category', 'Application', 'application-category'],
      ['application-Application', 'Application', 'application-category'],
    ])('opens from a link with %s', async (link, name, key) => {
      window.history.replaceState(null, '', `/admin/settings?tab=${link}`);
      render(<AdminSettingsPage />);
      await loaded();
      await waitFor(() => expect(tabKey()).toBe(key));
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
