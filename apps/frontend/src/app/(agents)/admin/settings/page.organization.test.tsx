// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';
import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import AdminSettingsPage from './page';
import { settingsRead } from './settingsRead';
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
vi.mock('@/lib/api/compute', async () => (await import('./settingsTestFixtures')).computeApiMock());

type Field = [key: string, category: string, label: string, kind?: 'boolean' | 'integer'];

// Real registry keys and categories, in registry order, which names tuning before the settings
// administrators change.
const FIELDS: Field[] = [
  ['log_level', 'Operations', 'Level'],
  ['github_request_timeout_s', 'Source control', 'GitHub timeout', 'integer'],
  ['mcp_registry_url', 'MCP', 'Registry'],
  ['mcp_allow_plain_http', 'MCP', 'Plain HTTP', 'boolean'],
  ['web_search_provider', 'Web search', 'Search with'],
  ['site.app_name', 'Appearance', 'Service name'],
  ['compute.cloudlab_api_url', 'Compute', 'API address'],
  ['compute.poll_seconds', 'Compute', 'Check servers every', 'integer'],
  ['web_base_url', 'Sign-in', 'Web address'],
  ['github_app_id', 'Source control', 'App ID'],
  ['queue_alert_after_s', 'Operations', 'Alert when a turn waits', 'integer'],
  ['attachments.max_file_bytes', 'Attachments', 'Largest file', 'integer'],
  ['attachments.staged_retention_hours', 'Attachments', 'Keep unsent uploads for', 'integer'],
  ['goals.arm_after_seconds', 'Goals', 'Start after', 'integer'],
  ['control_signing_secret', 'Security', 'Server signing key'],
  ['default_execution_profile', 'Execution', 'Isolation'],
  ['trust_proxy_headers', 'Security', 'Trust client addresses from the proxy', 'boolean'],
  ['runtime_registry_url', 'Agent versions', 'Package registry'],
  ['model_sign_in.name', 'Model sign-in', 'Provider name'],
  [
    'subscription.codex.enabled',
    'Bring your own subscription',
    'Codex with a ChatGPT plan',
    'boolean',
  ],
  ['accounts.signup_enabled', 'Accounts', 'Public sign-up', 'boolean'],
  ['accounts.login_per_15min', 'Accounts', 'Sign-ins per account and address', 'integer'],
];

function snapshot(over: Partial<AgentAdminSettings> = {}): AgentAdminSettings {
  const initial = (kind: Field[3]) => (kind === 'boolean' ? false : kind === 'integer' ? 60 : '');
  return {
    revision: 1,
    definitions: FIELDS.map(([key, category, label, kind]) => ({
      key,
      category,
      label,
      description: '',
      kind: kind ?? 'string',
      default: initial(kind),
      ...(kind === 'integer' ? { minimum: 60, maximum: 86400 } : {}),
      secret: false,
    })),
    values: Object.fromEntries(FIELDS.map(([key, , , kind]) => [key, initial(kind)])),
    secret_configured: {},
    ...over,
  };
}

function open(path = '/admin/settings', settings = snapshot()) {
  vi.mocked(getAgentAdminSettings).mockResolvedValue(settings);
  window.history.replaceState(null, '', path);
  render(<AdminSettingsPage />);
}

function panel(name: string): HTMLElement {
  const tab = screen.getByRole('tab', { name });
  return document.getElementById(tab.getAttribute('aria-controls')!)!;
}

function section(label: string): HTMLDetailsElement | null {
  return screen.getByLabelText(label).closest('details');
}

function summary(label: string): HTMLElement {
  return section(label)!.querySelector('summary')!;
}

beforeEach(() => {
  vi.clearAllMocks();
  followAddressBar();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

describe('settings categories', () => {
  it('lists every section in one list, in the order a deployment is set up', async () => {
    open();
    const sections = screen.getByRole('navigation', { name: 'Settings sections' });
    await settingsRead();
    expect(
      within(sections)
        .getAllByRole('tab')
        .map((tab) => tab.textContent),
    ).toEqual([
      'General',
      'Accounts',
      'Content',
      'Models',
      'Integrations',
      'Compute',
      'Sandbox',
      'Agent versions',
      'Operations',
      'Admin tokens',
    ]);
    // The navigation names it once, so screen readers do not read the name twice.
    expect(screen.getAllByRole('tablist')).toHaveLength(1);
    expect(screen.getAllByLabelText('Settings sections')).toEqual([sections]);
    expect(within(sections).queryByRole('heading')).not.toBeInTheDocument();
    expect(within(sections).queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'General' })).toHaveAttribute('aria-selected', 'true');
    expect(within(panel('General')).getByLabelText('Service name')).toBeVisible();
    expect(within(panel('General')).getByLabelText('Web address')).toBeVisible();
    for (const tab of ['General', 'Agent versions']) {
      expect(within(panel(tab)).queryByText('Advanced')).not.toBeInTheDocument();
    }
  });

  it('puts source control, MCP and web search in Integrations, and security in Operations with its keys under Advanced', async () => {
    open();
    await settingsRead();
    for (const name of ['Source control', 'MCP', 'Web search', 'Security']) {
      expect(screen.queryByRole('tab', { name })).not.toBeInTheDocument();
    }
    for (const label of ['App ID', 'Registry', 'Search with']) {
      expect(within(panel('Integrations')).getByLabelText(label)).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole('tab', { name: 'Operations' }));
    const operations = panel('Operations');
    const logging = within(operations).getByLabelText('Level');
    const key = within(operations).getByLabelText('Server signing key');
    expect(logging.compareDocumentPosition(key) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(logging).toBeVisible();
    expect(key).not.toBeVisible();
    expect(section('Server signing key')).not.toHaveAttribute('open');
  });

  it('heads the shown section once, with no explanation under it', async () => {
    open();
    await settingsRead();
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'General',
    ]);
    expect(screen.getAllByRole('button', { name: 'Refresh settings' })).toHaveLength(1);
    expect(screen.queryByText('Changes require review')).not.toBeInTheDocument();

    for (const name of ['Compute', 'Sandbox']) {
      fireEvent.click(screen.getByRole('tab', { name }));
      expect(screen.getByRole('heading', { name, level: 2 })).toBeVisible();
      expect(screen.queryByText(/apply to every sandbox server/)).not.toBeInTheDocument();
    }
  });

  it('shows the execution and compute categories on the Sandbox and Compute tabs', async () => {
    open('/admin/settings?tab=sandbox');
    await screen.findByLabelText('Isolation');
    expect(within(panel('Sandbox')).getByLabelText('Isolation')).toBeVisible();
    expect(screen.getAllByRole('tab', { name: 'Compute' })).toHaveLength(1);
    for (const name of ['Execution', 'CloudLab']) {
      expect(screen.queryByRole('tab', { name })).not.toBeInTheDocument();
    }

    fireEvent.click(screen.getByRole('tab', { name: 'Compute' }));
    const compute = panel('Compute');
    expect(within(compute).getByLabelText('API address')).toBeVisible();
    expect(within(compute).getByLabelText('Check servers every')).not.toBeVisible();
  });
});

describe('important settings first, tuning under Advanced', () => {
  it('shows the important settings of a tab first and keeps its tuning collapsed', async () => {
    // Integrations gathers several registry categories.
    const tab = 'Integrations';
    const important = 'App ID';
    const advanced = 'GitHub timeout';
    open();
    await settingsRead();
    fireEvent.click(screen.getByRole('tab', { name: tab }));
    const shown = within(panel(tab)).getByLabelText(important);
    const tuning = within(panel(tab)).getByLabelText(advanced);
    expect(shown).toBeVisible();
    expect(section(important)).toBeNull();
    expect(within(panel(tab)).getByRole('heading', { name: 'Advanced' })).toBeVisible();
    expect(tuning).not.toBeVisible();
    expect(section(advanced)).not.toHaveAttribute('open');
    expect(summary(advanced)).toHaveTextContent(/All at default$/);
    expect(shown.compareDocumentPosition(tuning) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(summary(advanced));
    expect(tuning).toBeVisible();
  });
});

describe('reaching a collapsed setting', () => {
  it('opens Advanced for a search result, then focuses and scrolls to the setting', async () => {
    open();
    await settingsRead();
    const input = screen.getByLabelText('Trust client addresses from the proxy');
    const scroll = vi.fn();
    input.scrollIntoView = scroll;

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search settings' }), {
      target: { value: 'trust client' },
    });
    fireEvent.click(
      within(screen.getByRole('region', { name: 'Settings search results' })).getByRole('button', {
        name: 'Open Trust client addresses from the proxy in Operations · Session security · Advanced',
      }),
    );

    await waitFor(() => expect(input).toHaveFocus());
    expect(input).toBeVisible();
    expect(section('Trust client addresses from the proxy')).toHaveAttribute('open');
    expect(screen.getByRole('tab', { name: 'Operations' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(scroll).toHaveBeenCalledWith({ block: 'center' });
  });

  it('opens Advanced for a link to the setting, on the tab that hosts it', async () => {
    open('/admin/settings#application-setting-compute.poll_seconds');
    const input = await screen.findByLabelText('Check servers every');
    await waitFor(() => expect(input).toHaveFocus());
    expect(input).toBeVisible();
    expect(screen.getByRole('tab', { name: 'Compute' })).toHaveAttribute('aria-selected', 'true');
    expect(new URLSearchParams(window.location.search).get('tab')).toBe('compute');
  });

  it('opens Advanced for a missing setting the setup notice links to', async () => {
    open(
      '/admin/settings',
      snapshot({
        setup: {
          required: true,
          groups: [
            {
              key: 'security',
              label: 'Session security',
              required: true,
              needs_setup: true,
              missing: [
                { key: 'trust_proxy_headers', label: 'Trust client addresses from the proxy' },
              ],
            },
          ],
          bootstrap_missing: [],
        },
      }),
    );
    const [link] = await screen.findAllByRole('link', {
      name: 'Trust client addresses from the proxy',
    });
    const input = screen.getByLabelText('Trust client addresses from the proxy');
    expect(input).not.toBeVisible();
    fireEvent.click(link);
    await waitFor(() => expect(input).toHaveFocus());
    expect(input).toBeVisible();
    expect(panel('Operations')).toBeVisible();
    expect(new URLSearchParams(window.location.search).get('tab')).toBe('operations');
  });
});

describe('edits under Advanced', () => {
  const label = 'Alert when a turn waits';

  it('keeps an unsaved change and its error in view until it is taken back', async () => {
    open('/admin/settings?tab=operations');
    const input = await screen.findByLabelText(label);
    fireEvent.click(summary(label));
    fireEvent.change(input, { target: { value: '5' } });
    expect(within(section(label)!).getByRole('alert')).toHaveTextContent('Between 60 and 86,400.');

    // Closing the group would hide the change, so it stays open.
    fireEvent.click(summary(label));
    expect(input).toBeVisible();
    expect(summary(label)).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(screen.getByRole('tab', { name: 'General' }));
    expect(screen.getByRole('tab', { name: 'Operations' })).toHaveTextContent('Operations1');
    // From another tab, the bar leads to what is wrong.
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    await waitFor(() => expect(input).toHaveFocus());
    expect(input).toBeVisible();
    expect(input).toHaveValue('5');

    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    fireEvent.click(summary(label));
    expect(section(label)).not.toHaveAttribute('open');
    expect(setAgentAdminSettings).not.toHaveBeenCalled();
  });

  it('is saved with the other changes of the page, and then counted as changed', async () => {
    open('/admin/settings?tab=operations');
    fireEvent.change(await screen.findByLabelText(label), { target: { value: '120' } });
    fireEvent.change(screen.getByLabelText('Level'), {
      target: { value: 'DEBUG' },
    });
    const changes = { queue_alert_after_s: 120, log_level: 'DEBUG' };
    const current = snapshot();
    vi.mocked(setAgentAdminSettings).mockResolvedValue({
      ...current,
      revision: 2,
      values: { ...current.values, ...changes },
    });
    const review = await openReview();
    expect(review).toHaveAccessibleName('Review 2 changes');
    saveIn(review);
    await waitFor(() => expect(review).not.toBeInTheDocument());
    expect(vi.mocked(setAgentAdminSettings).mock.calls.map(([values]) => values)).toEqual([
      changes,
    ]);
    expect(summary(label)).toHaveTextContent(/1 changed$/);
  });
});
