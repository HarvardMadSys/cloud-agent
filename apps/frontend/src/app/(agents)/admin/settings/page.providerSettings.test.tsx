// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import { chooseOption } from '@/components/ui/__tests__/select';
import { saveBar } from '@/components/features/admin/values/editingTestHelpers';
import AdminSettingsPage from './page';
import { settingsRead } from './settingsRead';
import { accountProviderSnapshot } from './settingsTestFixtures';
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

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/admin/settings');
  followAddressBar();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

function searchResults(query: string): string[] {
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
    target: { value: query },
  });
  const region = screen.queryByRole('region', { name: 'Settings search results' });
  if (!region) return [];
  return within(region)
    .queryAllByRole('button')
    .map((button) => button.getAttribute('aria-label') ?? '');
}

function field(key: string): HTMLElement | null {
  return document.getElementById(`application-setting-${key}`);
}

describe('settings search over provider settings', () => {
  it('finds only fields that apply and leads to the provider that governs the rest', async () => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue(
      accountProviderSnapshot({ 'accounts.sms_provider': 'tencent' }),
    );
    render(<AdminSettingsPage />);
    await settingsRead();

    expect(searchResults('SMTP host')).toEqual(['Open SMTP host in Accounts · Account email']);
    expect(searchResults('Tencent SES sender')).toEqual([]);
    expect(searchResults('Tencent SMS template')).toEqual([]);
    expect(searchResults('SecretKey')).toEqual([]);
    expect(searchResults('tencent sms')).toEqual([
      'Open Phone sign-in in Accounts · Phone sign-in',
    ]);
    expect(searchResults('tencent ses')).toEqual([
      'Open Send email with in Accounts · Account email',
    ]);

    fireEvent.click(
      within(screen.getByRole('region', { name: 'Settings search results' })).getByRole('button', {
        name: 'Open Send email with in Accounts · Account email',
      }),
    );
    await waitFor(() => expect(field('accounts.email_provider')).toHaveFocus());
  });

  it('follows an unsaved provider choice and never opens a field it hides', async () => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue(accountProviderSnapshot());
    render(<AdminSettingsPage />);
    await settingsRead();
    chooseOption(screen.getByRole('combobox', { name: 'Send email with' }), 'Tencent SES');

    expect(searchResults('SMTP host')).toEqual([]);
    expect(searchResults('SecretKey')).toEqual([
      'Open SecretKey in Accounts · Tencent Cloud credentials',
    ]);
    fireEvent.click(
      within(screen.getByRole('region', { name: 'Settings search results' })).getByRole('button', {
        name: 'Open SecretKey in Accounts · Tencent Cloud credentials',
      }),
    );
    await waitFor(() => expect(field('accounts.tencent_secret_key')).toHaveFocus());

    // The unsaved choice is withdrawn: a link to a credential opens the provider instead.
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    expect(searchResults('SecretKey')).toEqual([]);
    window.location.hash = '#application-setting-accounts.tencent_secret_key';
    await waitFor(() => expect(field('accounts.email_provider')).toHaveFocus());
    expect(field('accounts.tencent_secret_key')).toBeNull();
  });
});
