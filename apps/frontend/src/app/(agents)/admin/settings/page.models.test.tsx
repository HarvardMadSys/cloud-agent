// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import AdminSettingsPage from './page';
import { settingsRead } from './settingsRead';
import { applicationSnapshot } from './settingsTestFixtures';
import { followAddressBar } from '../searchParamsTestFixtures';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers', async () => ({
  useT: (await import('@/components/providers/LocaleProvider')).useT,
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

function snapshot() {
  const base = applicationSnapshot();
  const added = (key: string, label: string, category: string) => ({
    key,
    label,
    description: '',
    category,
    kind: 'string' as const,
    default: '',
    secret: false,
  });
  return applicationSnapshot({
    definitions: [
      ...base.definitions,
      added('subscription.codex.enabled', 'Codex sign-in', 'Bring your own subscription'),
      added('model_sign_in.name', 'Provider name', 'Model sign-in'),
    ],
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/admin/settings');
  followAddressBar();
  vi.mocked(getAgentAdminSettings).mockResolvedValue(snapshot());
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.history.replaceState(null, '', '/');
});

function search(query: string): HTMLElement {
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
    target: { value: query },
  });
  return screen.getByRole('region', { name: 'Settings search results' });
}

describe('the Models tab of admin Settings', () => {
  it('holds how owners sign in with a provider and which subscriptions they may bring', async () => {
    render(<AdminSettingsPage />);
    await settingsRead();
    fireEvent.click(screen.getByRole('tab', { name: 'Models' }));
    // `?tab=models` is where the connections were, and leads to their page.
    expect(window.location.search).toBe('?tab=models-category');
    const panel = screen.getByRole('tabpanel', { name: 'Models' });
    expect(
      within(panel)
        .getAllByRole('heading', { level: 4 })
        .map((heading) => heading.textContent),
    ).toEqual(['Provider sign-in', 'Bring your own subscription']);
    expect(within(panel).getByLabelText('Provider name')).toBeVisible();
    expect(within(panel).getByLabelText('Codex sign-in')).toBeVisible();
  });

  it('opens from the link on the Models page', async () => {
    window.history.replaceState(null, '', '/admin/settings?tab=models-category');
    render(<AdminSettingsPage />);
    await settingsRead();
    expect(screen.getByRole('tab', { name: 'Models' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByLabelText('Provider name')).toBeVisible();
  });
});

describe('the connections in the search of admin Settings', () => {
  it('are found by what they are about, and lead to their page', async () => {
    render(<AdminSettingsPage />);
    await settingsRead();
    for (const query of ['provided models', 'daily budget', 'price', 'cost', 'model relay']) {
      expect(
        within(search(query)).getByRole('link', { name: 'Open Provided models in Models' }),
      ).toHaveAttribute('href', '/admin/models');
    }
  });

  it('are named in the administrator’s language, on a page that is English otherwise', async () => {
    await loadDictionary('zh-CN');
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AdminSettingsPage />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    await settingsRead();
    const lang = (element: Element) => element.closest('[lang]')?.getAttribute('lang');
    const results = search('提供的模型');
    const result = within(results).getByRole('link', { name: '打开「模型」中的「提供的模型」' });
    expect(lang(result)).toBe('zh-Hans');
    expect(lang(within(results).getByText('提供的模型'))).toBe('zh-Hans');
    expect(lang(within(results).getByText('模型'))).toBe('zh-Hans');
    expect(lang(screen.getByRole('searchbox', { name: 'Search settings' }))).toBe('en');
    expect(lang(screen.getByRole('tab', { name: 'Models' }))).toBe('en');
  });
});
