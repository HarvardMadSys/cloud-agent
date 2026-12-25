// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';

import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/lib/api/admin', () => ({
  getAgentRunnerHosts: vi.fn(),
  setAgentHostSettings: vi.fn(),
  setAgentRuntimeVersion: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/compute', async () => (await import('./settingsTestFixtures')).computeApiMock());
vi.mock('@/lib/api/adminRuntimeUpgrades', () => ({
  getRuntimeUpgrades: vi.fn(async () => ({ runtimes: [], registry_waiting_on: [] })),
  getRuntimeVersions: vi.fn(),
  requestRuntimeUpgrade: vi.fn(),
}));
vi.mock('@/lib/api/adminTokens', async () => (await import('./settingsTestFixtures')).tokensMock());
vi.mock('@/lib/api/adminArchiveSettings', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminArchiveSettings')>()),
  getSandboxArchiveSettings: vi.fn(),
  updateSandboxArchiveSettings: vi.fn(),
}));

import { getAgentRunnerHosts, setAgentHostSettings, setAgentRuntimeVersion } from '@/lib/api/admin';
import {
  getSandboxArchiveSettings,
  updateSandboxArchiveSettings,
} from '@/lib/api/adminArchiveSettings';
import {
  getRuntimeUpgrades,
  getRuntimeVersions,
  requestRuntimeUpgrade,
} from '@/lib/api/adminRuntimeUpgrades';
import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';
import { getCloudLabDefaults, saveCloudLabDefaults } from '@/lib/api/compute';

import { categoryTabKey } from './settingsOrganization';
import { openAbout } from '../aboutTestFixtures';
import AdminSettingsPage from './page';
import { settingsRead } from './settingsRead';
import {
  applicationSnapshot,
  hostSettingDefinitions,
  resourceDefinitions,
  sandboxArchiveSettings,
  upgrades,
} from './settingsTestFixtures';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';

import { deferred } from '@/test/deferred';
import { followAddressBar } from '../searchParamsTestFixtures';

const list = vi.mocked(getAgentRunnerHosts);
const setLimit = vi.mocked(setAgentHostSettings);
const setVersion = vi.mocked(setAgentRuntimeVersion);
const cloudLabDefaults = {
  project: 'mad-cloudlab',
  duration: 4,
  profile_project: 'cloud-agent',
  profile_name: 'kata-node',
  ssh_username: 'researcher',
  node_types: ['r6615', 'c6620', 'r650', 'r6525', 'c6525-100g', 'c6525-25g'],
  node_type_binding: 'phystype',
};

const getArchiveSettings = vi.mocked(getSandboxArchiveSettings);
const updateArchiveSettings = vi.mocked(updateSandboxArchiveSettings);

const archiveSettings = sandboxArchiveSettings();

async function advancedField(label: string) {
  const shown = await screen.findByLabelText(shownLabel(label));
  expect(shown).not.toBeVisible();
  fireEvent.click(within(shown.closest('details')!).getByText('Advanced'));
  return editField(label);
}

function host(over: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return {
    host: 'runner-a',
    status: 'online',
    enrolled: true,
    active: false,
    sandbox_runtime: 'io.containerd.kata.v2',
    labels: {},
    runtime_versions: { 'claude-code': '2.1.220' },
    runtime_versions_available: { 'claude-code': ['2.1.220', '2.1.235'] },
    settings_desired: {},
    settings_applied: { agent_timeout_s: 3600, terminal_max_sessions: 64 },
    settings_local: { agent_timeout_s: 3600, terminal_max_sessions: 64 },
    sandbox_archive_settings_applied_revision: 1,
    ...over,
  } as AgentRunnerHost;
}

function pool(over: Partial<AgentRunnerHostPool> = {}): AgentRunnerHostPool {
  return {
    hosts: [host()],
    active_host: null,
    runtime_versions: {},
    execution_profile: 'untrusted-kata-v1',
    observed_at: '2026-10-08T00:00:00Z',
    host_settings: {},
    host_setting_definitions: hostSettingDefinitions,
    ...over,
  };
}

const shownLabel = (label: string) => label.replace(/ for all servers$/, '');

/** A field after its card's Edit. */
function editField(label: string): HTMLElement {
  let field = screen.queryByLabelText(label) ?? screen.getByLabelText(shownLabel(label));
  if (!field.matches('input,select,textarea,[role="combobox"]') || field.matches(':disabled')) {
    const group = field.closest('form')!.parentElement!;
    const edit = within(group).queryByRole('button', { name: /^Edit / });
    if (edit) fireEvent.click(edit);
    const replace = within(group).queryByRole('button', {
      name: new RegExp(`^(Replace|Set) ${label}$`),
    });
    if (replace) fireEvent.click(replace);
    field = screen.getByLabelText(label);
  }
  return field;
}
async function loadedField(label: string) {
  await screen.findByLabelText(shownLabel(label));
  return editField(label);
}

function submit(control: HTMLElement) {
  fireEvent.submit(control.closest('form')!);
  const review = screen.queryByRole('dialog', { name: 'Review changes' });
  const apply = review && within(review).queryByRole('button', { name: 'Apply changes' });
  if (apply) fireEvent.click(apply);
}

async function refusedReview() {
  const review = screen.getByRole('dialog', { name: 'Review changes' });
  const { textContent } = await within(review).findByRole('alert');
  fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
  return textContent;
}

type SettingsTab = string;

function selectSettingsTab(name: SettingsTab) {
  fireEvent.click(screen.getByRole('tab', { name }));
}

function renderSettings(tab: SettingsTab = 'Application') {
  const view = render(<AdminSettingsPage />);
  if (tab !== 'Application') selectSettingsTab(tab);
  return view;
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, '', '/admin/settings');
  followAddressBar();
  list.mockReset().mockResolvedValue(pool());
  setLimit.mockReset();
  setVersion.mockReset();
  vi.mocked(getCloudLabDefaults).mockReset().mockResolvedValue({ defaults: cloudLabDefaults });
  vi.mocked(saveCloudLabDefaults).mockReset();
  getArchiveSettings.mockReset().mockResolvedValue(archiveSettings);
  updateArchiveSettings.mockReset();
  vi.mocked(getRuntimeUpgrades).mockReset().mockResolvedValue(upgrades([]));
  vi.mocked(getRuntimeVersions)
    .mockReset()
    .mockImplementation(async (runtime) => ({
      runtime,
      versions: [],
      deprecated: null,
      error: null,
    }));
  vi.mocked(requestRuntimeUpgrade).mockReset();
  vi.mocked(getAgentAdminSettings).mockReset().mockResolvedValue({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
  });
  vi.mocked(setAgentAdminSettings).mockReset();
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('admin Settings', () => {
  it('opens Application settings', async () => {
    renderSettings();
    await screen.findByText('No application settings are available.');
    expect(screen.getByRole('tabpanel', { name: 'Application' })).toBeVisible();
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Application',
    ]);
    selectSettingsTab('Agent versions');
    expect(screen.getByRole('heading', { name: 'Agent versions' })).toBeVisible();
    expect(screen.queryByLabelText('New sandbox location')).not.toBeInTheDocument();
    expect(screen.queryByText('Runtime settings')).not.toBeInTheDocument();
    expect(openAbout('Agent versions')).toHaveTextContent(
      'Existing sessions and their forks keep theirs.',
    );
    expect(screen.queryByText(/EXTRA_VERSIONS/)).not.toBeInTheDocument();
    selectSettingsTab('Sandbox');
    expect(screen.getByRole('heading', { name: 'Sandbox' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Sandbox archives' })).toBeVisible();
  });

  it('keeps tab selection in the URL, loads CloudLab once on first selection, and follows external navigation without losing drafts', async () => {
    window.history.replaceState(null, '', '/admin/settings?context=keep#details');
    renderSettings();
    await screen.findByText('No application settings are available.');
    expect(getCloudLabDefaults).not.toHaveBeenCalled();
    selectSettingsTab('Compute');
    expect(window.location.search).toBe('?context=keep&tab=compute');
    expect(window.location.hash).toBe('#details');
    const project = await screen.findByLabelText('CloudLab project');
    fireEvent.change(project, { target: { value: 'draft-project' } });
    act(() => window.history.replaceState(null, '', '/admin/settings?tab=versions'));
    expect(screen.getByRole('tab', { name: 'Agent versions' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    act(() => window.history.replaceState(null, '', '/admin/settings?tab=compute'));
    expect(screen.getByRole('tabpanel', { name: 'Compute' })).toBeVisible();
    expect(screen.getByLabelText('CloudLab project')).toHaveValue('draft-project');
    selectSettingsTab('Application');
    expect(window.location.search).toBe('');
    expect(getCloudLabDefaults).toHaveBeenCalledTimes(1);
  });

  it('preserves unsaved application, version, and sandbox drafts when switching tabs', async () => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue({
      revision: 1,
      definitions: [
        {
          key: 'site.app_name',
          label: 'Application name',
          description: 'Name shown in the application.',
          category: 'Appearance',
          kind: 'string',
          default: 'Cloud Agent',
          secret: false,
        },
      ],
      values: { 'site.app_name': 'Cloud Agent' },
      secret_configured: {},
    });
    renderSettings();
    fireEvent.change(await loadedField('Application name'), {
      target: { value: 'My agent' },
    });
    selectSettingsTab('Agent versions');
    chooseOption(await screen.findByLabelText('Claude Code'), '2.1.235');
    selectSettingsTab('Sandbox');
    fireEvent.change(await loadedField('Turn time limit for all servers'), {
      target: { value: '2' },
    });

    selectSettingsTab('General');
    expect(screen.getByLabelText('Application name')).toHaveValue('My agent');
    expect(screen.getByRole('button', { name: 'Review Branding changes' })).toBeEnabled();
    selectSettingsTab('Agent versions');
    expect(screen.getByLabelText('Claude Code')).toHaveTextContent('2.1.235');
    selectSettingsTab('Sandbox');
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(2);
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
    expect(list).toHaveBeenCalledTimes(1);
    expect(setAgentAdminSettings).not.toHaveBeenCalled();
    expect(setVersion).not.toHaveBeenCalled();
    expect(setLimit).not.toHaveBeenCalled();
  });

  it('recovers from an initial read failure without claiming the settings are empty', async () => {
    list.mockRejectedValueOnce(new Error('Service unavailable'));
    renderSettings('Agent versions');
    expect(await screen.findByRole('alert')).toHaveTextContent('Service unavailable');
    expect(
      screen.queryByText('No server has reported available versions yet.'),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByLabelText('Claude Code');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('lists a setting this frontend has never heard of with the others', async () => {
    list.mockResolvedValue(
      pool({
        host_setting_definitions: [
          ...hostSettingDefinitions,
          { ...hostSettingDefinitions[0], key: 'future_limit', label: 'Future limit' },
        ],
      }),
    );
    renderSettings('Sandbox');
    await screen.findByLabelText('Future limit');
    const card = screen.getByRole('heading', { name: 'Sandbox defaults' }).closest('section')!;
    expect(within(card).getByLabelText('Future limit')).toBeInTheDocument();
  });
});

describe('application category tabs', () => {
  beforeEach(() => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
  });

  it('groups every API category with the other settings tabs, with one visible panel', async () => {
    renderSettings();
    await settingsRead();
    const tablist = screen.getByRole('navigation', { name: 'Settings sections' });
    const fixed = ['Compute', 'Sandbox', 'Agent versions', 'Admin tokens'];
    const names = ['General', 'Accounts', ...fixed, 'Future / category ✓'];
    expect(
      within(tablist)
        .getAllByRole('tab')
        .map((tab) => tab.textContent),
    ).toEqual([...names.slice(0, 2), 'Models', ...names.slice(2)]);
    expect(screen.getAllByRole('tablist')).toHaveLength(1);
    expect(screen.queryByRole('tab', { name: 'Application' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('navigation', { name: 'Application setting categories' }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByRole('tabpanel', { hidden: true })).toHaveLength(names.length + 1);
    expect(screen.getAllByRole('button', { name: 'Refresh settings', hidden: true })).toHaveLength(
      1,
    );
    expect(screen.getByRole('heading', { name: 'General', level: 2 })).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'General', level: 3 })).not.toBeInTheDocument();

    for (const name of names) {
      selectSettingsTab(name);
      const tab = within(tablist).getByRole('tab', { name });
      const panel = screen.getByRole('tabpanel', { name });
      expect(screen.getAllByRole('tabpanel')).toEqual([panel]);
      expect(tab).toHaveAttribute('aria-selected', 'true');
      expect(tab).toHaveAttribute('tabindex', '0');
      expect(tab).toHaveAttribute('aria-controls', panel.id);
      expect(panel).toHaveAttribute('aria-labelledby', tab.id);
      expect(panel).toBeVisible();
      for (const otherName of names.filter((other) => other !== name)) {
        const otherTab = within(tablist).getByRole('tab', { name: otherName });
        expect(otherTab).toHaveAttribute('aria-selected', 'false');
        expect(otherTab).toHaveAttribute('tabindex', '-1');
        expect(document.getElementById(otherTab.getAttribute('aria-controls')!)).not.toBeVisible();
      }
    }
    expect(screen.getByLabelText('Application name')).toBeInTheDocument();
    expect(screen.getByLabelText('Registration enabled')).toBeInTheDocument();
    expect(screen.getByLabelText('Future limit')).toBeInTheDocument();
    selectSettingsTab('Compute');
    expect(
      screen.queryByRole('button', { name: 'Refresh settings', hidden: true }),
    ).not.toBeInTheDocument();
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
  });

  it('navigates across the dynamic categories and fixed tabs with Arrow, Home, and End keys', async () => {
    renderSettings();
    await settingsRead();
    screen.getByRole('tab', { name: 'General' }).focus();
    const move = (key: string, name: string) => {
      fireEvent.keyDown(document.activeElement!, { key });
      const tab = screen.getByRole('tab', { name });
      expect(tab).toHaveFocus();
      expect(tab).toHaveAttribute('aria-selected', 'true');
      expect(screen.getByRole('tabpanel', { name })).toBeVisible();
    };
    move('ArrowRight', 'Accounts');
    move('End', 'Future / category ✓');
    move('ArrowRight', 'General');
    move('ArrowUp', 'Future / category ✓');
    move('ArrowLeft', 'Admin tokens');
    move('ArrowLeft', 'Agent versions');
    move('Home', 'General');
    move('ArrowDown', 'Accounts');
  });

  it('retains a direct category URL while loading and keeps keyboard focus on that category when the loading Application tab is replaced', async () => {
    const pending = deferred<AgentAdminSettings>();
    vi.mocked(getAgentAdminSettings).mockReturnValueOnce(pending.promise);
    const tab = categoryTabKey('Future / category ✓');
    window.history.replaceState(
      null,
      '',
      `/admin/settings?context=keep&tab=${encodeURIComponent(tab)}`,
    );
    const query = window.location.search;
    renderSettings();
    const loadingTab = screen.getByRole('tab', { name: 'Application' });
    expect(loadingTab).toHaveAttribute('aria-selected', 'true');
    expect(window.location.search).toBe(query);
    loadingTab.focus();
    expect(loadingTab).toHaveFocus();
    await act(async () => pending.resolve(applicationSnapshot()));
    const category = screen.getByRole('tab', { name: 'Future / category ✓' });
    expect(loadingTab).not.toBeInTheDocument();
    expect(category).toHaveAttribute('aria-selected', 'true');
    expect(category).toHaveFocus();
    expect(screen.getByLabelText('Future limit')).toBeVisible();
    expect(screen.getAllByRole('tabpanel')).toHaveLength(1);
    expect(window.location.search).toBe(query);
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(category, { key: 'ArrowLeft' });
    expect(screen.getByRole('tab', { name: 'Admin tokens' })).toHaveFocus();
  });

  it('keeps focus outside the tabs when the application categories finish loading', async () => {
    const pending = deferred<AgentAdminSettings>();
    vi.mocked(getAgentAdminSettings).mockReturnValueOnce(pending.promise);
    window.history.replaceState(null, '', '/admin/settings?tab=missing');
    renderSettings();
    screen.getByRole('tab', { name: 'Application' }).focus();
    const outside = document.body.appendChild(document.createElement('button'));
    outside.focus();
    await act(async () => pending.resolve(applicationSnapshot()));
    expect(screen.getByRole('tab', { name: 'General' })).toHaveAttribute('aria-selected', 'true');
    expect(outside).toHaveFocus();
    outside.remove();
  });

  it('moves focus to the first remaining category when polling removes the focused tab', async () => {
    vi.useFakeTimers();
    renderSettings();
    await vi.waitFor(() => selectSettingsTab('Future / category ✓'));
    const removedTab = screen.getByRole('tab', { name: 'Future / category ✓' });
    removedTab.focus();
    const current = applicationSnapshot();
    vi.mocked(getAgentAdminSettings).mockResolvedValueOnce({
      ...current,
      revision: 2,
      definitions: current.definitions.filter((definition) => definition.key !== 'future.maximum'),
    });
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(removedTab).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'General' })).toHaveFocus();
    expect(screen.getByRole('tabpanel', { name: 'General' })).toBeVisible();
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(2);
  });

  it.each(['', '?tab=application-missing'])(
    'opens the first API category for the default or an unknown URL %s',
    async (query) => {
      window.history.replaceState(null, '', `/admin/settings${query}`);
      renderSettings();
      expect(await screen.findByRole('tab', { name: 'General' })).toHaveAttribute(
        'aria-selected',
        'true',
      );
      expect(screen.getByRole('tabpanel', { name: 'General' })).toBeVisible();
      expect(getCloudLabDefaults).not.toHaveBeenCalled();
    },
  );

  it('uses stable category IDs in the URL and follows navigation without refetching or losing drafts', async () => {
    window.history.replaceState(null, '', '/admin/settings?context=keep#details');
    renderSettings();
    await screen.findByRole('tab', { name: 'Future / category ✓' });
    selectSettingsTab('Future / category ✓');
    expect(new URLSearchParams(window.location.search).get('tab')).toBe(
      categoryTabKey('Future / category ✓'),
    );
    expect(new URLSearchParams(window.location.search).get('context')).toBe('keep');
    expect(window.location.hash).toBe('#details');
    fireEvent.change(editField('Future limit'), { target: { value: '25' } });
    act(() =>
      window.history.replaceState(
        null,
        '',
        `/admin/settings?tab=${encodeURIComponent(categoryTabKey('Accounts'))}`,
      ),
    );
    expect(screen.getByRole('tabpanel', { name: 'Accounts' })).toBeVisible();
    act(() =>
      window.history.replaceState(
        null,
        '',
        `/admin/settings?tab=${encodeURIComponent(categoryTabKey('Future / category ✓'))}`,
      ),
    );
    expect(screen.getByLabelText('Future limit')).toHaveValue(25);
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
  });

  it('shares one write lock across category tabs', async () => {
    const pending = deferred<AgentAdminSettings>();
    vi.mocked(setAgentAdminSettings).mockReturnValueOnce(pending.promise);
    renderSettings();
    await settingsRead();
    selectSettingsTab('Accounts');
    chooseOption(editField('Registration enabled'), 'Disabled');
    selectSettingsTab('General');
    const name = editField('Application name');
    fireEvent.change(name, { target: { value: 'Saved application' } });
    submit(name);
    selectSettingsTab('Accounts');
    expect(screen.getByLabelText('Registration enabled')).toBeDisabled();
    expect(
      screen.getByRole('button', { name: 'Review Accounts changes', hidden: true }),
    ).toBeDisabled();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(screen.getByLabelText('More actions for Registration enabled')).toBeDisabled();
    submit(screen.getByLabelText('Registration enabled'));
    expect(setAgentAdminSettings).toHaveBeenCalledTimes(1);
    const current = applicationSnapshot();
    await act(async () =>
      pending.resolve({
        ...current,
        revision: 2,
        values: { ...current.values, 'site.app_name': 'Saved application' },
      }),
    );
    expect(screen.getByRole('combobox', { name: 'Registration enabled' })).toHaveTextContent(
      'Disabled',
    );
    expect(screen.getByRole('button', { name: 'Review Accounts changes' })).toBeEnabled();
  });

  it('removes every settings panel when the application API revokes access', async () => {
    renderSettings();
    await screen.findByRole('tab', { name: 'General' });
    vi.mocked(getAgentAdminSettings).mockRejectedValueOnce(
      new APIError('FORBIDDEN', 'Forbidden', 403),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await screen.findByRole('heading', { name: 'Admin access required' });
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    expect(screen.queryByRole('tabpanel', { hidden: true })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Application name')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Registration enabled')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Future limit')).not.toBeInTheDocument();
  });

  it.each(['hosts', 'CloudLab'])(
    'aborts the application read and stops polling when %s revokes access',
    async (source) => {
      vi.useFakeTimers();
      const applicationRead = deferred<AgentAdminSettings>();
      const protectedRead = deferred<never>();
      vi.mocked(getAgentAdminSettings).mockReturnValueOnce(applicationRead.promise);
      if (source === 'hosts') list.mockReturnValueOnce(protectedRead.promise);
      if (source === 'archives') getArchiveSettings.mockReturnValueOnce(protectedRead.promise);
      if (source === 'CloudLab')
        vi.mocked(getCloudLabDefaults).mockReturnValueOnce(protectedRead.promise);
      renderSettings(source === 'CloudLab' ? 'Compute' : 'Application');
      await vi.waitFor(() => expect(getAgentAdminSettings).toHaveBeenCalledTimes(1));
      const signal = vi.mocked(getAgentAdminSettings).mock.calls[0][0]!;
      expect(signal.aborted).toBe(false);
      await act(async () => protectedRead.reject(new APIError('FORBIDDEN', 'Forbidden', 403)));
      expect(screen.getByRole('heading', { name: 'Admin access required' })).toBeVisible();
      expect(signal.aborted).toBe(true);
      await act(async () => applicationRead.resolve(applicationSnapshot()));
      await act(async () => vi.advanceTimersByTimeAsync(90_000));
      expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Application name')).not.toBeInTheDocument();
    },
  );

  it('aborts an application save when another settings API revokes access', async () => {
    vi.useFakeTimers();
    const pendingSave = deferred<AgentAdminSettings>();
    const protectedRead = deferred<never>();
    vi.mocked(setAgentAdminSettings).mockReturnValueOnce(pendingSave.promise);
    vi.mocked(getCloudLabDefaults).mockReturnValueOnce(protectedRead.promise);
    renderSettings();
    await vi.waitFor(() => expect(screen.getByLabelText('Application name')).toBeVisible());
    const name = editField('Application name');
    fireEvent.change(name, { target: { value: 'Saved application' } });
    submit(name);
    const signal = vi.mocked(setAgentAdminSettings).mock.calls[0][2]!;
    expect(signal.aborted).toBe(false);
    selectSettingsTab('Compute');
    await act(async () => protectedRead.reject(new APIError('FORBIDDEN', 'Forbidden', 403)));
    expect(screen.getByRole('heading', { name: 'Admin access required' })).toBeVisible();
    expect(signal.aborted).toBe(true);
    const current = applicationSnapshot();
    await act(async () =>
      pendingSave.resolve({
        ...current,
        revision: 2,
        values: { ...current.values, 'site.app_name': 'Saved application' },
      }),
    );
    await act(async () => vi.advanceTimersByTimeAsync(90_000));
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
    expect(setAgentAdminSettings).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Application name')).not.toBeInTheDocument();
  });
});

describe('agent versions', () => {
  it('offers the server default before every version the pool holds', async () => {
    renderSettings('Agent versions');
    const select = await screen.findByLabelText('Claude Code');
    expect(optionNames(select)).toEqual(['Server default (2.1.220)', '2.1.220', '2.1.235']);
    expect(select).toHaveTextContent(/^Server default/);
    expect(
      within(select.closest('form')!).getByRole('button', { name: 'Review change' }),
    ).toBeDisabled();
  });

  it('explains an unavailable menu without hiding the section', async () => {
    list.mockResolvedValue(pool({ hosts: [host({ runtime_versions_available: null })] }));
    renderSettings('Agent versions');
    await screen.findByText('No server has reported available versions yet.');
    expect(screen.getByRole('heading', { name: 'Agent versions' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Claude Code')).not.toBeInTheDocument();
    const inventory = screen.getByRole('table', {
      name: 'Agent versions installed on each server',
    });
    expect(inventory).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Installed versions' })).toBeVisible();
    const row = within(inventory).getByRole('row', {
      name: 'runner-a Claude Code 2.1.220 Not reported',
    });
    expect(within(row).getByText('2.1.220')).toBeVisible();
  });

  it('keeps an unavailable saved version visible and lets the admin clear it', async () => {
    list.mockResolvedValue(pool({ hosts: [], runtime_versions: { 'claude-code': '2.1.235' } }));
    setVersion.mockResolvedValue(pool({ hosts: [] }));
    renderSettings('Agent versions');
    const select = await screen.findByLabelText('Claude Code');
    expect(select).toHaveTextContent('2.1.235');
    expect(screen.getByText('2.1.235 (unavailable)')).toBeInTheDocument();
    chooseOption(select, /^Server default/);
    submit(select);
    await waitFor(() => expect(setVersion).toHaveBeenCalledWith('claude-code', null));
  });

  it('names a server that lacks the chosen version, before and after Save', async () => {
    const lacking = host({
      host: 'runner-b',
      runtime_versions_available: { 'claude-code': ['2.1.220'] },
    });
    list.mockResolvedValue(pool({ hosts: [host(), lacking] }));
    setVersion.mockResolvedValue(
      pool({ hosts: [host(), lacking], runtime_versions: { 'claude-code': '2.1.235' } }),
    );
    renderSettings('Agent versions');
    const select = await screen.findByLabelText('Claude Code');
    expect(screen.queryByText(/Not on runner-b/)).not.toBeInTheDocument();
    chooseOption(select, '2.1.235');
    expect(
      screen.getByText('Not on runner-b: new sandboxes there would use 2.1.220.'),
    ).toBeInTheDocument();
    submit(select);
    expect(
      await screen.findByText('Not on runner-b: new sandboxes there use 2.1.220.'),
    ).toBeInTheDocument();
  });

  it('says when the servers do not agree on a default', async () => {
    list.mockResolvedValue(
      pool({
        hosts: [host(), host({ host: 'runner-b', runtime_versions: { 'claude-code': '2.1.235' } })],
      }),
    );
    renderSettings('Agent versions');
    const select = await screen.findByLabelText('Claude Code');
    expect(optionNames(select)[0]).toBe('Server default (varies by server)');
  });
});

describe('global limits', () => {
  it.each([
    ['Container CPU', 'sandbox_cpu_millicores', 'vCPU', '1.25', 1250],
    ['Container memory', 'sandbox_memory_mib', 'GiB', '8', 8192],
  ] as const)(
    'saves %s in the API unit and tracks application separately',
    async (label, key, unit, amount, value) => {
      const defaults = Object.fromEntries(
        resourceDefinitions.map((definition) => [definition.key, definition.default]),
      );
      const resourcePool = pool({
        host_setting_definitions: resourceDefinitions,
        hosts: [host({ settings_applied: defaults })],
      });
      list.mockResolvedValue(resourcePool);
      setLimit.mockResolvedValue({ ...resourcePool, host_settings: { [key]: value } });
      renderSettings('Sandbox');

      const input = await loadedField(`${label} for all servers`);
      chooseOption(screen.getByLabelText(`${label} for all servers unit`), unit);
      fireEvent.change(input, { target: { value: amount } });
      submit(input);

      await waitFor(() => expect(setLimit).toHaveBeenCalledWith({ [key]: value }));
      expect(await screen.findByText('Applied on 0 of 1 server')).toBeInTheDocument();
    },
  );

  it('saves zero disk quota as a value and clears it separately', async () => {
    const resourcePool = pool({
      host_setting_definitions: resourceDefinitions,
      host_settings: { sandbox_disk_mib: 20480 },
    });
    list.mockResolvedValue(resourcePool);
    setLimit.mockResolvedValueOnce({ ...resourcePool, host_settings: { sandbox_disk_mib: 0 } });
    setLimit.mockResolvedValueOnce({ ...resourcePool, host_settings: {} });
    renderSettings('Sandbox');

    const input = await loadedField('Container disk for all servers');
    fireEvent.change(input, { target: { value: '0' } });
    submit(input);
    await waitFor(() => expect(setLimit).toHaveBeenCalledWith({ sandbox_disk_mib: 0 }));
    await screen.findByLabelText('Container disk');
    editField('Container disk for all servers');
    fireEvent.click(screen.getByRole('button', { name: 'Use deployment default' }));
    submit(screen.getByLabelText('Container disk for all servers'));
    await waitFor(() => expect(setLimit).toHaveBeenCalledWith({ sandbox_disk_mib: null }));
  });

  it('rejects an out-of-range value without sending it', async () => {
    renderSettings('Sandbox');
    const input = await loadedField('Turn time limit for all servers');
    fireEvent.change(input, { target: { value: '30' } });
    submit(input);
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a value from 1 min to 1 d.');
    expect(setLimit).not.toHaveBeenCalled();
  });

  it('retains a draft after a rejected save, then saves one value and reports actual application separately', async () => {
    setLimit.mockRejectedValueOnce(new Error('Could not save'));
    setLimit.mockResolvedValueOnce(pool({ host_settings: { agent_timeout_s: 7200 } }));
    renderSettings('Sandbox');
    const input = await loadedField('Turn time limit for all servers');
    expect(screen.getAllByText('Deployment default: 1 h')).toHaveLength(1);
    expect(screen.getByLabelText('Turn time limit for all servers unit')).toHaveTextContent('h');
    fireEvent.change(input, { target: { value: '2' } });
    submit(input);
    expect(await refusedReview()).toContain('Could not save');
    expect(input).toHaveValue(2);
    submit(input);
    expect(await screen.findByText('Applied on 0 of 1 server')).toBeInTheDocument();
    expect(screen.getByText('2 h')).toBeInTheDocument();
    expect(setLimit).toHaveBeenCalledTimes(2);
    expect(setLimit).toHaveBeenNthCalledWith(1, { agent_timeout_s: 7200 });
    expect(setLimit).toHaveBeenNthCalledWith(2, { agent_timeout_s: 7200 });
  });

  it('warns before a shorter terminal lifetime closes open terminals', async () => {
    renderSettings('Sandbox');
    const input = await advancedField('Terminal max lifetime for all servers');
    expect(input).toBeVisible();
    fireEvent.change(input, { target: { value: '4' } });
    expect(screen.getByText('Open terminals older than 4 h will close.')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: '12' } });
    expect(screen.queryByText(/Open terminals older than/)).not.toBeInTheDocument();
  });

  it('names the server that sets its own value', async () => {
    list.mockResolvedValue(
      pool({ hosts: [host({ settings_desired: { terminal_max_sessions: 128 } })] }),
    );
    renderSettings('Sandbox');
    expect(await advancedField('Terminals per server for all servers')).toBeVisible();
    expect(await screen.findByText(/runner-a sets its own \(128\)/)).toBeInTheDocument();
  });
});
