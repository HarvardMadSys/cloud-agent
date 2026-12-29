// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';
import type { RuntimeUpgradeItem } from '@/lib/api/adminRuntimeUpgrades';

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

import AdminSettingsPage from './page';
import { settingsRead } from './settingsRead';
import {
  applicationSnapshot,
  hostSettingDefinitions,
  runtimeUpgrade,
  sandboxArchiveSettings,
  upgradeProgress,
  upgrades,
} from './settingsTestFixtures';
import { chooseOption, openSelect, optionNames } from '@/components/ui/__tests__/select';
import { saveBar } from '@/components/features/admin/values/editingTestHelpers';
import { applyChanges } from '@/test/reviewedSettings';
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

function expectVisibleSetting(field: HTMLElement) {
  expect(field).toBeVisible();
  expect(field.closest('details:not([open])')).toBeNull();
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
    host_settings_revision: 0,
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

const applyReview = () => applyChanges(screen.getByRole('dialog', { name: 'Review changes' }));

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

describe('settings search', () => {
  function searchFor(query: string) {
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
      target: { value: query },
    });
    return screen.getByRole('region', { name: 'Settings search results' });
  }

  it.each([
    // One guard serves both keys, so each key and each composition signal appears once.
    { key: 'Enter', isComposing: true, keyCode: 13, signal: 'native composition' },
    { key: 'Escape', isComposing: false, keyCode: 229, signal: 'legacy IME key code' },
  ])(
    'ignores $key with $signal while composing a search',
    async ({ key, isComposing, keyCode }) => {
      renderSettings('Sandbox');
      await screen.findByLabelText('Turn time limit');
      const input = screen.getByRole('searchbox', { name: 'Search settings' });
      act(() => input.focus());
      fireEvent.compositionStart(input);
      const results = searchFor('claude code');
      expect(
        within(results).getByRole('button', { name: 'Open Claude Code in Agent versions' }),
      ).toBeVisible();

      expect(fireEvent.keyDown(input, { key, isComposing, keyCode })).toBe(true);
      expect(input).toHaveValue('claude code');
      expect(input).toHaveFocus();
      expect(screen.getByRole('region', { name: 'Settings search results' })).toBe(results);
      expect(screen.getByRole('tabpanel', { name: 'Sandbox' })).toBeVisible();
      expect(screen.getByRole('tab', { name: 'Sandbox' })).toHaveAttribute('aria-selected', 'true');

      fireEvent.compositionEnd(input);
      fireEvent.keyDown(input, { key });
      expect(input).toHaveValue('');
      expect(
        screen.queryByRole('region', { name: 'Settings search results' }),
      ).not.toBeInTheDocument();
      if (key === 'Enter') {
        await waitFor(() => expect(screen.getByLabelText('Claude Code')).toHaveFocus());
        expect(screen.getByRole('tabpanel', { name: 'Agent versions' })).toBeVisible();
      } else {
        expect(input).toHaveFocus();
        expect(screen.getByRole('tabpanel', { name: 'Sandbox' })).toBeVisible();
      }
    },
  );

  it('selects an unfamiliar server-defined category with Enter without losing an application draft', async () => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue(applicationSnapshot());
    renderSettings();
    const applicationName = await loadedField('Application name');
    fireEvent.change(applicationName, { target: { value: 'Unsaved application name' } });

    const results = searchFor('future.maximum');
    expect(within(results).getAllByRole('button')).toHaveLength(1);
    fireEvent.keyDown(screen.getByRole('searchbox', { name: 'Search settings' }), {
      key: 'Enter',
    });

    const future = screen.getByLabelText('Future limit');
    await waitFor(() => expect(future).toHaveFocus());
    expect(screen.getByRole('tabpanel', { name: 'Future / category ✓' })).toBeVisible();
    expect(screen.getByRole('searchbox', { name: 'Search settings' })).toHaveValue('');
    expect(applicationName).toBeInTheDocument();
    expect(applicationName).not.toBeVisible();
    expect(applicationName).toHaveValue('Unsaved application name');

    fireEvent.click(
      within(searchFor('application name')).getByRole('button', {
        name: 'Open Application name in General',
      }),
    );
    await waitFor(() => expect(applicationName).toHaveFocus());
    expect(screen.getByRole('textbox', { name: 'Application name' })).toBe(applicationName);
    expect(saveBar()).toHaveTextContent('1 unsaved change');
    expect(getAgentAdminSettings).toHaveBeenCalledTimes(1);
  });

  it('searches CloudLab before visiting it and focuses its template field after defaults arrive', async () => {
    const pending = deferred<{ defaults: typeof cloudLabDefaults }>();
    vi.mocked(getCloudLabDefaults).mockReturnValueOnce(pending.promise);
    renderSettings();
    await screen.findByText('No application settings are available.');

    const results = searchFor('cloudlab template name');
    expect(getCloudLabDefaults).not.toHaveBeenCalled();
    fireEvent.click(
      within(results).getByRole('button', {
        name: 'Open Template name in Compute',
      }),
    );
    expect(screen.getByRole('tabpanel', { name: 'Compute' })).toBeVisible();
    expect(getCloudLabDefaults).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText('Template name')).not.toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: 'Search settings' })).toHaveValue('');

    await act(async () => pending.resolve({ defaults: cloudLabDefaults }));
    const input = await screen.findByLabelText('Template name');
    await waitFor(() => expect(input.closest('[data-form-field]')).toHaveFocus());
    expectVisibleSetting(input);
    expect(saveCloudLabDefaults).not.toHaveBeenCalled();
  });

  it('keeps a new search focused when defaults arrive for an earlier CloudLab result', async () => {
    const pending = deferred<{ defaults: typeof cloudLabDefaults }>();
    vi.mocked(getCloudLabDefaults).mockReturnValueOnce(pending.promise);
    renderSettings();
    await screen.findByText('No application settings are available.');
    fireEvent.click(
      within(searchFor('cloudlab template name')).getByRole('button', {
        name: 'Open Template name in Compute',
      }),
    );
    expect(getCloudLabDefaults).toHaveBeenCalledTimes(1);

    const searchInput = screen.getByRole('searchbox', { name: 'Search settings' });
    act(() => searchInput.focus());
    searchFor('claude code');
    await act(async () => pending.resolve({ defaults: cloudLabDefaults }));

    const oldTarget = await screen.findByLabelText('Template name');
    expect(searchInput).toHaveFocus();
    expect(searchInput).toHaveValue('claude code');
    expect(
      within(screen.getByRole('region', { name: 'Settings search results' })).getByRole('button', {
        name: 'Open Claude Code in Agent versions',
      }),
    ).toBeVisible();
    expectVisibleSetting(oldTarget);
  });

  it('cancels delayed CloudLab result focus when the user chooses another tab', async () => {
    const pending = deferred<{ defaults: typeof cloudLabDefaults }>();
    vi.mocked(getCloudLabDefaults).mockReturnValueOnce(pending.promise);
    renderSettings();
    await screen.findByText('No application settings are available.');
    fireEvent.click(
      within(searchFor('cloudlab template name')).getByRole('button', {
        name: 'Open Template name in Compute',
      }),
    );

    const sandboxTab = screen.getByRole('tab', { name: 'Sandbox' });
    act(() => sandboxTab.focus());
    fireEvent.click(sandboxTab);
    await act(async () => pending.resolve({ defaults: cloudLabDefaults }));
    const oldTarget = await screen.findByLabelText('Template name');
    expect(sandboxTab).toHaveFocus();
    expect(screen.getByRole('tabpanel', { name: 'Sandbox' })).toBeVisible();

    const cloudLabTab = screen.getByRole('tab', { name: 'Compute' });
    act(() => cloudLabTab.focus());
    fireEvent.click(cloudLabTab);
    expect(cloudLabTab).toHaveFocus();
    expectVisibleSetting(oldTarget);
  });

  it('focuses the current value when an application result is read-only', async () => {
    const current = applicationSnapshot();
    vi.mocked(getAgentAdminSettings).mockResolvedValue({
      ...current,
      definitions: current.definitions.map((definition) => ({
        ...definition,
        read_only: definition.key === 'future.maximum',
      })),
    });
    renderSettings();
    await settingsRead();
    fireEvent.click(
      within(searchFor('future limit')).getByRole('button', {
        name: 'Open Future limit in Future / category ✓',
      }),
    );

    const input = screen.getByLabelText('Future limit');
    expect(input).toHaveTextContent('10');
    expect(input).toHaveAccessibleDescription('Set by the deployment');
    await waitFor(() => expect(input).toHaveFocus());
    expect(screen.getByRole('tabpanel', { name: 'Future / category ✓' })).toBeVisible();
  });

  it('keeps the current section for no matches and clears search with Escape or the clear button', async () => {
    renderSettings('Sandbox');
    await screen.findByLabelText('Turn time limit');
    const input = screen.getByRole('searchbox', { name: 'Search settings' });
    const results = searchFor('no-such-setting-ever');
    expect(within(results).getByRole('status')).toHaveTextContent('No settings found.');
    expect(within(results).queryByRole('button')).not.toBeInTheDocument();
    input.focus();
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(input).toHaveValue('no-such-setting-ever');
    expect(screen.getByRole('tabpanel', { name: 'Sandbox' })).toBeVisible();

    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input).toHaveValue('');
    expect(input).toHaveFocus();
    expect(
      screen.queryByRole('region', { name: 'Settings search results' }),
    ).not.toBeInTheDocument();
    searchFor('CloudLab');
    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(input).toHaveValue('');
    expect(input).toHaveFocus();
    expect(
      screen.queryByRole('region', { name: 'Settings search results' }),
    ).not.toBeInTheDocument();
    expect(getCloudLabDefaults).not.toHaveBeenCalled();
  });
});

describe('polling and account boundaries', () => {
  it('preserves drafts while polling, then updates application status', async () => {
    vi.useFakeTimers();
    renderSettings('Agent versions');
    await vi.waitFor(() => expect(screen.getByLabelText('Claude Code')).toBeInTheDocument());
    chooseOption(screen.getByLabelText('Claude Code'), '2.1.235');
    selectSettingsTab('Sandbox');
    fireEvent.change(editField('Turn time limit for all servers'), {
      target: { value: '2' },
    });
    await vi.advanceTimersByTimeAsync(30_000);
    expect(screen.getByLabelText('Claude Code')).toHaveTextContent('2.1.235');
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(2);

    setLimit.mockResolvedValue(pool({ host_settings: { agent_timeout_s: 7200 } }));
    submit(screen.getByLabelText('Turn time limit for all servers'));
    await vi.waitFor(() =>
      expect(screen.getByText('Applied on 0 of 1 server')).toBeInTheDocument(),
    );
    list.mockResolvedValue(
      pool({
        host_settings: { agent_timeout_s: 7200 },
        hosts: [host({ settings_applied: { agent_timeout_s: 7200 } })],
      }),
    );
    await vi.advanceTimersByTimeAsync(30_000);
    expect(screen.getByText('In use on 1 server')).toBeInTheDocument();
  });

  it('waits for Save, sends the choice, takes the returned snapshot, and discards a read that started before the save', async () => {
    vi.useFakeTimers();
    renderSettings('Agent versions');
    await vi.waitFor(() => expect(screen.getByLabelText('Claude Code')).toBeInTheDocument());
    let finishPoll!: (value: AgentRunnerHostPool) => void;
    list.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishPoll = resolve;
        }),
    );
    await vi.advanceTimersByTimeAsync(30_000);
    setVersion.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.235' } }));
    const select = screen.getByLabelText('Claude Code');
    chooseOption(select, '2.1.235');
    expect(setVersion).not.toHaveBeenCalled();
    submit(select);
    await vi.waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent(
        'New Claude Code sandboxes use 2.1.235.',
      ),
    );
    expect(setVersion).toHaveBeenCalledWith('claude-code', '2.1.235');
    expect(screen.getByLabelText('Claude Code')).toHaveTextContent('2.1.235');
    expect(
      within(screen.getByLabelText('Claude Code').closest('form')!).getByRole('button', {
        name: 'Review change',
      }),
    ).toBeDisabled();
    finishPoll(pool());
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getByLabelText('Claude Code')).toHaveTextContent('2.1.235');
  });

  it('keeps the last snapshot on a failed poll and labels the failure', async () => {
    vi.useFakeTimers();
    renderSettings('Agent versions');
    await vi.waitFor(() => expect(screen.getByLabelText('Claude Code')).toBeInTheDocument());
    list.mockRejectedValue(new Error('Connection lost'));
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByRole('alert')).toHaveTextContent('Connection lost');
    expect(screen.getByLabelText('Claude Code')).toBeInTheDocument();
  });

  it('clears protected data and stops polling when admin access is revoked', async () => {
    vi.useFakeTimers();
    renderSettings('Agent versions');
    await vi.waitFor(() => expect(screen.getByLabelText('Claude Code')).toBeInTheDocument());
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
      target: { value: 'Claude Code' },
    });
    expect(screen.getByRole('region', { name: 'Settings search results' })).toBeInTheDocument();
    list.mockRejectedValue(new APIError('FORBIDDEN', 'Forbidden', 403));
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByLabelText('Claude Code')).not.toBeInTheDocument();
    expect(screen.queryByRole('searchbox', { name: 'Search settings' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Settings search results' }),
    ).not.toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('does not apply a pending save after the page closes and opens again', async () => {
    let finishSave!: (value: AgentRunnerHostPool) => void;
    setVersion.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishSave = resolve;
        }),
    );
    const view = renderSettings('Agent versions');
    const select = await screen.findByLabelText('Claude Code');
    chooseOption(select, '2.1.235');
    submit(select);
    view.unmount();
    renderSettings('Agent versions');
    expect(await screen.findByLabelText('Claude Code')).toHaveTextContent(/^Server default/);
    finishSave(pool({ runtime_versions: { 'claude-code': '2.1.235' } }));
    await waitFor(() =>
      expect(screen.getByLabelText('Claude Code')).toHaveTextContent(/^Server default/),
    );
    expect(screen.queryByText(/sandboxes use/)).not.toBeInTheDocument();
  });
});

describe('agent updates', () => {
  const listUpdates = vi.mocked(getRuntimeUpgrades);
  const startUpdate = vi.mocked(requestRuntimeUpgrade);

  const update = (over: Partial<RuntimeUpgradeItem> = {}) =>
    runtimeUpgrade({
      runtime: 'claude-code',
      current_version: '2.1.220',
      latest_version: '2.1.300',
      update_available: true,
      ...over,
    });

  const downloading = (progress: number) =>
    update({ update_available: false, upgrade: upgradeProgress({ version: '2.1.300', progress }) });

  it('offers the latest release and shows the dinosaur while every server downloads it', async () => {
    listUpdates.mockResolvedValue(upgrades([update()]));
    startUpdate.mockResolvedValue(upgrades([downloading(5)]));
    renderSettings('Agent versions');
    const button = await screen.findByRole('button', { name: 'Update to 2.1.300' });
    listUpdates.mockResolvedValue(upgrades([downloading(5)]));
    fireEvent.click(button);
    applyReview();
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.300'));
    const bar = await screen.findByRole('progressbar', {
      name: 'Downloading Claude Code 2.1.300 on every server',
    });
    expect(bar).toHaveAttribute('aria-valuenow', '5');
    expect(screen.queryByRole('button', { name: 'Update to 2.1.300' })).not.toBeInTheDocument();
  });

  it('reads progress while downloading, then shows the update and refreshes the menu', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    listUpdates.mockResolvedValue(upgrades([downloading(40)]));
    renderSettings('Agent versions');
    expect(await screen.findByRole('progressbar')).toHaveAttribute('aria-valuenow', '40');
    const reads = list.mock.calls.length;
    listUpdates.mockResolvedValue(
      upgrades([
        update({
          current_version: '2.1.300',
          update_available: false,
          upgrade: {
            ...downloading(100).upgrade!,
            state: 'updated',
            progress: 100,
            activated_at: 'x',
          },
        }),
      ]),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3_100);
    });
    expect(await screen.findByText('Updated to 2.1.300.')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(reads));
  });

  it('rolls an update back to the version new chats used before', async () => {
    listUpdates.mockResolvedValue(
      upgrades([
        update({
          current_version: '2.1.300',
          update_available: false,
          upgrade: {
            ...downloading(100).upgrade!,
            state: 'updated',
            progress: 100,
            previous_version: '2.1.235',
            activated_at: '2026-10-15T00:05:00Z',
          },
        }),
      ]),
    );
    setVersion.mockResolvedValue(pool({ runtime_versions: { 'claude-code': '2.1.235' } }));
    renderSettings('Agent versions');
    fireEvent.click(await screen.findByRole('button', { name: 'Roll back to 2.1.235' }));
    applyReview();
    await waitFor(() => expect(setVersion).toHaveBeenCalledWith('claude-code', '2.1.235'));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'New Claude Code sandboxes use 2.1.235 again.',
    );
  });

  it('says which server failed and retries the same version', async () => {
    listUpdates.mockResolvedValue(
      upgrades([
        update({
          update_available: false,
          upgrade: {
            ...downloading(0).upgrade!,
            state: 'failed',
            error: 'runner-a: npm could not download claude-code 2.1.300',
          },
        }),
      ]),
    );
    startUpdate.mockResolvedValue(upgrades([downloading(5)]));
    renderSettings('Agent versions');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Updating to 2.1.300 failed; new chats still use 2.1.220. runner-a: npm could not download',
    );
    // It never switched, so there is nothing to roll back.
    expect(screen.queryByRole('button', { name: /Roll back/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    applyReview();
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.300'));
    expect(await screen.findByRole('progressbar')).toBeInTheDocument();
  });

  it('says when a server could not download a chosen version, and retries it', async () => {
    listUpdates.mockResolvedValue(
      upgrades([
        update({
          current_version: '2.1.235',
          upgrade: {
            ...downloading(0).upgrade!,
            version: '2.1.235',
            state: 'failed',
            error: 'runner-b: npm could not download claude-code 2.1.235',
            activated_at: '2026-10-15T00:05:00Z',
            kind: 'selection',
          },
        }),
      ]),
    );
    startUpdate.mockResolvedValue(upgrades([update({ current_version: '2.1.235' })]));
    renderSettings('Agent versions');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Some servers could not download 2.1.235; they start new chats on their own default. ' +
        'runner-b: npm could not download',
    );
    // A chosen version is not an update.
    expect(screen.queryByRole('button', { name: /Roll back/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    applyReview();
    await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.235'));
  });

  describe('any npm release', () => {
    const releases = vi.mocked(getRuntimeVersions);
    const npm = (versions: string[], over: { deprecated?: string; error?: string } = {}) =>
      releases.mockImplementation(async (runtime) => ({
        runtime,
        versions,
        deprecated: over.deprecated ?? null,
        error: over.error ?? null,
      }));

    it('lists releases the servers lack, and downloads one before switching to it', async () => {
      listUpdates.mockResolvedValue(upgrades([update()]));
      npm(['2.1.300', '2.1.250', '2.1.235', '2.1.220']);
      startUpdate.mockResolvedValue(upgrades([downloading(5)]));
      renderSettings('Agent versions');

      const menu = await screen.findByLabelText('Claude Code');
      await waitFor(() => expect(optionNames(menu)).toContain('2.1.250'));
      // What the servers hold, then what npm has besides, newest first.
      const groups = within(openSelect(menu)).getAllByRole('group');
      expect(
        groups.map(
          (group) => document.getElementById(group.getAttribute('aria-labelledby')!)?.textContent,
        ),
      ).toEqual(['On servers', 'Download from npm']);
      expect(
        within(groups[1])
          .getAllByRole('option')
          .map((option) => option.textContent),
      ).toEqual(['2.1.300', '2.1.250']);
      expect(releases).toHaveBeenCalledWith('claude-code', expect.anything());

      chooseOption(menu, '2.1.250');
      fireEvent.click(screen.getByRole('button', { name: 'Review change' }));
      expect(screen.getByRole('dialog', { name: 'Review changes' })).toHaveTextContent(
        '1 server downloads and checks 2.1.250 first; new sandboxes switch once every server has it.',
      );
      applyReview();

      await waitFor(() => expect(startUpdate).toHaveBeenCalledWith('claude-code', '2.1.250'));
      expect(setVersion).not.toHaveBeenCalled();
      expect(await screen.findByRole('progressbar')).toBeInTheDocument();
    });

    it('says when npm deprecates the whole package, and when it cannot list releases', async () => {
      listUpdates.mockResolvedValue(
        upgrades([
          update({ runtime: 'pi', current_version: '0.73.1', latest_version: '0.73.1' }),
          update({ runtime: 'codex', current_version: '0.145.0', latest_version: '0.162.1' }),
        ]),
      );
      const moved = {
        runtime: 'pi',
        versions: ['0.73.1', '0.72.1'],
        deprecated: 'please use @earendil-works/pi-coding-agent instead going forward',
        error: null,
      };
      const unreachable = {
        runtime: 'codex',
        versions: [],
        deprecated: null,
        error: 'npm answered 503 for @openai/codex',
      };
      releases.mockImplementation(async (runtime) => (runtime === 'pi' ? moved : unreachable));
      list.mockResolvedValue(
        pool({
          hosts: [
            host({
              runtime_versions: { pi: '0.73.1', codex: '0.145.0' },
              runtime_versions_available: { pi: ['0.73.1'], codex: ['0.145.0'] },
            }),
          ],
        }),
      );
      renderSettings('Agent versions');

      expect(
        await screen.findByText(
          'npm marks this package deprecated: please use @earendil-works/pi-coding-agent instead going forward',
        ),
      ).toBeInTheDocument();
      expect(
        await screen.findByText('Could not list npm releases: npm answered 503 for @openai/codex'),
      ).toBeInTheDocument();
      expect(optionNames(screen.getByLabelText('Codex'))).toContain('0.145.0');
    });
  });

  it('says when the agent is current, and why it could not check', async () => {
    listUpdates.mockResolvedValue(
      upgrades([
        update({ latest_version: '2.1.220', update_available: false }),
        update({
          runtime: 'codex',
          current_version: '0.145.0',
          latest_version: null,
          latest_error: 'could not reach the npm registry: ConnectError',
          update_available: false,
        }),
      ]),
    );
    list.mockResolvedValue(
      pool({
        hosts: [
          host({
            runtime_versions: { 'claude-code': '2.1.220', codex: '0.145.0' },
            runtime_versions_available: { 'claude-code': ['2.1.220'], codex: ['0.145.0'] },
          }),
        ],
      }),
    );
    renderSettings('Agent versions');
    expect(await screen.findByText('Up to date (latest 2.1.220).')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Could not check for a newer version: could not reach the npm registry: ConnectError',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Update to/ })).not.toBeInTheDocument();
  });
});
