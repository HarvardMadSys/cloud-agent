// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSyncExternalStore } from 'react';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { listOperatorModelConnections } from '@/lib/api/adminOperatorModels';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import AdminSettingsPage from './page';
import { providedList, refusal } from './providedModelsTestFixtures';
import { applicationSnapshot } from './settingsTestFixtures';

// The Models tab of Admin → Settings: where it sits, when it reads the server,
// and how search and a link reach it.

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
vi.mock('@/components/providers', async () => ({
  // The shared connection pieces the section reuses translate through here.
  useT: (await import('@/components/providers/LocaleProvider')).useT,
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
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getCloudLabDefaults: vi.fn(() => new Promise(() => {})),
  getChameleonDefaults: vi.fn(() => new Promise(() => {})),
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
vi.mock('@/lib/api/adminOperatorModels', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminOperatorModels')>()),
  listOperatorModelConnections: vi.fn(),
}));

beforeEach(() => {
  vi.clearAllMocks();
  search.value = '';
  window.history.replaceState(null, '', '/admin/settings');
  const replace = window.history.replaceState.bind(window.history);
  vi.spyOn(window.history, 'replaceState').mockImplementation((data, unused, url) => {
    replace(data, unused, url);
    search.set(window.location.search);
  });
  vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
  vi.mocked(listOperatorModelConnections).mockResolvedValue(providedList());
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

function tabNames(): (string | null)[] {
  return within(screen.getByRole('navigation', { name: 'Settings sections' }))
    .getAllByRole('tab')
    .map((tab) => tab.textContent);
}

describe('the Models tab of admin Settings', () => {
  it('sits after the account sections and before the servers, and reads nothing until opened', async () => {
    render(<AdminSettingsPage />);
    await waitFor(() => expect(getAgentAdminSettings).toHaveBeenCalled());
    const names = tabNames();
    expect(names.slice(names.indexOf('Models') - 1, names.indexOf('Models') + 2)).toEqual([
      'Accounts',
      'Models',
      'Compute',
    ]);
    expect(screen.getByRole('tab', { name: 'Models' })).toHaveAttribute('aria-selected', 'false');
    expect(listOperatorModelConnections).not.toHaveBeenCalled();
    expect(screen.queryByRole('region', { name: 'Models this deployment provides' })).toBeNull();
  });

  it('is not opened first when no category sits before it', async () => {
    const snapshot = applicationSnapshot();
    vi.mocked(getAgentAdminSettings).mockResolvedValue({
      ...snapshot,
      definitions: snapshot.definitions.map((definition) => ({
        ...definition,
        category: 'Security',
      })),
    });
    render(<AdminSettingsPage />);
    const operations = await screen.findByRole('tab', { name: 'Operations' });
    expect(tabNames()[0]).toBe('Models');
    expect(operations).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Models' })).toHaveAttribute('aria-selected', 'false');
    expect(listOperatorModelConnections).not.toHaveBeenCalled();
  });

  it('shows the provided connections as the one visible panel when selected', async () => {
    render(<AdminSettingsPage />);
    const tab = screen.getByRole('tab', { name: 'Models' });
    fireEvent.click(tab);
    expect(tab).toHaveAttribute('aria-selected', 'true');
    expect(tab).toHaveAttribute('tabindex', '0');
    const panel = screen.getByRole('tabpanel', { name: 'Models' });
    expect(screen.getAllByRole('tabpanel')).toEqual([panel]);
    expect(tab).toHaveAttribute('aria-controls', panel.id);
    expect(panel).toHaveAttribute('aria-labelledby', tab.id);
    expect(await within(panel).findByRole('article', { name: 'House models' })).toBeVisible();
    expect(window.location.search).toBe('?tab=models');
    expect(listOperatorModelConnections).toHaveBeenCalledTimes(1);
  });

  it('opens from a link, and keeps what it loaded while another tab is shown', async () => {
    window.history.replaceState(null, '', '/admin/settings?tab=models');
    render(<AdminSettingsPage />);
    expect(screen.getByRole('tab', { name: 'Models' })).toHaveAttribute('aria-selected', 'true');
    const panel = screen.getByRole('tabpanel', { name: 'Models' });
    await within(panel).findByRole('article', { name: 'House models' });

    fireEvent.click(screen.getByRole('tab', { name: 'Sandbox' }));
    expect(panel).not.toBeVisible();
    fireEvent.click(screen.getByRole('tab', { name: 'Models' }));
    expect(within(panel).getByRole('article', { name: 'House models' })).toBeVisible();
    // Switching away and back asked nothing again.
    expect(listOperatorModelConnections).toHaveBeenCalledTimes(1);
  });

  it('is found by settings search, which opens the tab at its heading', async () => {
    render(<AdminSettingsPage />);
    await waitFor(() => expect(getAgentAdminSettings).toHaveBeenCalled());
    for (const query of ['provided models', 'daily budget', 'price', 'cost', 'model relay']) {
      fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
        target: { value: query },
      });
      expect(
        within(screen.getByRole('region', { name: 'Settings search results' }))
          .getAllByRole('button')
          .map((button) => button.getAttribute('aria-label')),
      ).toContain('Open Provided models in Models');
    }
    fireEvent.click(screen.getByRole('button', { name: 'Open Provided models in Models' }));
    expect(screen.getByRole('tab', { name: 'Models' })).toHaveAttribute('aria-selected', 'true');
    // Focus lands on the section's heading at once, before its list has loaded.
    await waitFor(() =>
      expect(
        screen.getByRole('heading', { name: 'Models this deployment provides' }),
      ).toHaveFocus(),
    );
    expect(await screen.findByRole('button', { name: 'Add a provided connection' })).toBeVisible();
  });

  it('is named as a search result in the administrator’s language, as its words are', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.clear();
    render(
      <LocaleProvider>
        <LanguageMenu />
        {/* The settings are in English, and so is the page around them. */}
        <div lang="en">
          <AdminSettingsPage />
        </div>
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await screen.findByRole('tab', { name: '模型' });
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
      target: { value: '提供的模型' },
    });
    const result = screen.getByRole('button', { name: '打开「模型」中的「提供的模型」' });
    expect(result.closest('[lang]')).toHaveAttribute('lang', 'zh-Hans');
    window.localStorage.clear();
  });

  it('closes the whole page when the server says admin access has ended', async () => {
    vi.mocked(listOperatorModelConnections).mockRejectedValue(
      refusal('forbidden', 'Admin access required.', 403),
    );
    render(<AdminSettingsPage />);
    fireEvent.click(screen.getByRole('tab', { name: 'Models' }));
    expect(await screen.findByRole('heading', { name: 'Admin access required' })).toBeVisible();
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
  });

  it("is marked in the administrator's language, on a page that is English otherwise", async () => {
    await loadDictionary('zh-CN');
    window.localStorage.clear();
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AdminSettingsPage />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    const lang = (element: Element) => element.closest('[lang]')?.getAttribute('lang');
    const tab = await screen.findByRole('tab', { name: '模型' });
    expect(lang(tab)).toBe('zh-Hans');
    expect(lang(screen.getByRole('tab', { name: 'Sandbox' }))).toBe('en');
    expect(lang(screen.getByRole('searchbox', { name: 'Search settings' }))).toBe('en');

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
      target: { value: '提供的模型' },
    });
    const results = screen.getByRole('region', { name: 'Settings search results' });
    expect(lang(within(results).getByText('提供的模型'))).toBe('zh-Hans');
    expect(lang(within(results).getByText('模型'))).toBe('zh-Hans');

    fireEvent.click(tab);
    // So are the section's own heading and what it says the section sets.
    expect(lang(screen.getByRole('heading', { name: '模型', level: 2 }))).toBe('zh-Hans');
    expect(lang(screen.getByText(/^本部署向所有账号提供的模型/))).toBe('zh-Hans');
    expect(lang(await screen.findByRole('heading', { name: '本部署提供的模型' }))).toBe('zh-Hans');
    window.localStorage.clear();
  });
});
