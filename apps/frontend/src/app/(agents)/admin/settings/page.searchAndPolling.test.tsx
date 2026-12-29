// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';

import { APIError } from '@/lib/utils/errors';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/lib/api/admin', () => ({
  getAgentRunnerHosts: vi.fn(),
  setAgentHostSettings: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/compute', async () => (await import('./settingsTestFixtures')).computeApiMock());
vi.mock('@/lib/api/adminTokens', async () => (await import('./settingsTestFixtures')).tokensMock());
vi.mock('@/lib/api/adminArchiveSettings', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminArchiveSettings')>()),
  getSandboxArchiveSettings: vi.fn(),
  updateSandboxArchiveSettings: vi.fn(),
}));

import { getAgentRunnerHosts, setAgentHostSettings } from '@/lib/api/admin';
import {
  getSandboxArchiveSettings,
  updateSandboxArchiveSettings,
} from '@/lib/api/adminArchiveSettings';
import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';
import { getCloudLabDefaults, saveCloudLabDefaults } from '@/lib/api/compute';

import AdminSettingsPage from './page';
import { settingsRead } from './settingsRead';
import {
  applicationSnapshot,
  hostSettingDefinitions,
  sandboxArchiveSettings,
} from './settingsTestFixtures';
import { saveBar } from '@/components/features/admin/values/editingTestHelpers';
import { applyChanges } from '@/test/reviewedSettings';
import { deferred } from '@/test/deferred';
import { followAddressBar } from '../searchParamsTestFixtures';

const list = vi.mocked(getAgentRunnerHosts);
const setLimit = vi.mocked(setAgentHostSettings);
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
  vi.mocked(getCloudLabDefaults).mockReset().mockResolvedValue({ defaults: cloudLabDefaults });
  vi.mocked(saveCloudLabDefaults).mockReset();
  getArchiveSettings.mockReset().mockResolvedValue(archiveSettings);
  updateArchiveSettings.mockReset();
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
      const result = within(results).getByRole('link', { name: 'Open Claude Code in Agents' });
      expect(result).toHaveAttribute('href', '/admin/agents#agent-version-claude-code');
      const opened = vi.fn((event: Event) => event.preventDefault());
      result.addEventListener('click', opened);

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
      expect(opened).toHaveBeenCalledTimes(key === 'Enter' ? 1 : 0);
      expect(screen.getByRole('tabpanel', { name: 'Sandbox' })).toBeVisible();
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
      within(screen.getByRole('region', { name: 'Settings search results' })).getByRole('link', {
        name: 'Open Claude Code in Agents',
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
    renderSettings('Sandbox');
    await vi.waitFor(() => expect(screen.getByLabelText('Turn time limit')).toBeInTheDocument());
    fireEvent.change(editField('Turn time limit for all servers'), {
      target: { value: '2' },
    });
    await vi.advanceTimersByTimeAsync(30_000);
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

  it('takes the snapshot a save returns, and discards a read that started before the save', async () => {
    vi.useFakeTimers();
    renderSettings('Sandbox');
    await vi.waitFor(() => expect(screen.getByLabelText('Turn time limit')).toBeInTheDocument());
    const poll = deferred<AgentRunnerHostPool>();
    list.mockReturnValueOnce(poll.promise);
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    setLimit.mockResolvedValue(pool({ host_settings: { agent_timeout_s: 7200 } }));
    const input = editField('Turn time limit for all servers');
    fireEvent.change(input, { target: { value: '2' } });
    expect(setLimit).not.toHaveBeenCalled();
    submit(input);
    await vi.waitFor(() =>
      expect(screen.getByText('Applied on 0 of 1 server')).toBeInTheDocument(),
    );
    expect(setLimit).toHaveBeenCalledWith({ agent_timeout_s: 7200 });
    await act(async () => poll.resolve(pool()));
    expect(screen.getByText('Applied on 0 of 1 server')).toBeInTheDocument();
  });

  it('keeps the last snapshot on a failed poll and labels the failure', async () => {
    vi.useFakeTimers();
    renderSettings('Sandbox');
    await vi.waitFor(() => expect(screen.getByLabelText('Turn time limit')).toBeInTheDocument());
    list.mockRejectedValue(new Error('Connection lost'));
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByRole('alert')).toHaveTextContent('Connection lost');
    expect(screen.getByLabelText('Turn time limit')).toBeInTheDocument();
  });

  it('clears protected data and stops polling when admin access is revoked', async () => {
    vi.useFakeTimers();
    renderSettings('Sandbox');
    await vi.waitFor(() => expect(screen.getByLabelText('Turn time limit')).toBeInTheDocument());
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
      target: { value: 'Claude Code' },
    });
    expect(screen.getByRole('region', { name: 'Settings search results' })).toBeInTheDocument();
    list.mockRejectedValue(new APIError('FORBIDDEN', 'Forbidden', 403));
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(screen.getByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByLabelText('Turn time limit')).not.toBeInTheDocument();
    expect(screen.queryByRole('searchbox', { name: 'Search settings' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Settings search results' }),
    ).not.toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('does not apply a pending save after the page closes and opens again', async () => {
    const save = deferred<AgentRunnerHostPool>();
    setLimit.mockReturnValueOnce(save.promise);
    const view = renderSettings('Sandbox');
    const input = await loadedField('Turn time limit for all servers');
    fireEvent.change(input, { target: { value: '2' } });
    submit(input);
    expect(setLimit).toHaveBeenCalledOnce();
    view.unmount();
    renderSettings('Sandbox');
    await screen.findByLabelText('Turn time limit');
    await act(async () => save.resolve(pool({ host_settings: { agent_timeout_s: 7200 } })));
    expect(screen.queryByText('Applied on 0 of 1 server')).not.toBeInTheDocument();
  });
});
