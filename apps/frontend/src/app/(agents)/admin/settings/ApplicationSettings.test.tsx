// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentAdminSettings,
  setAgentAdminSettings,
  type AdminSettingDefinition,
  type AgentAdminSettings,
} from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

import { openAbout } from '../aboutTestFixtures';
import ApplicationSettings from './ApplicationSettings';
import { chooseOption } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

const read = vi.mocked(getAgentAdminSettings);
const write = vi.mocked(setAgentAdminSettings);

function snapshot(over: Partial<AgentAdminSettings> = {}): AgentAdminSettings {
  return {
    revision: 1,
    definitions: [
      {
        key: 'title',
        label: 'Product name',
        description: 'Name shown in the app.',
        category: 'Site',
        kind: 'string',
        default: 'Cloud Agent',
        secret: false,
      },
      {
        key: 'enabled',
        label: 'Registration',
        description: 'Allow new registrations.',
        category: 'Access',
        kind: 'boolean',
        default: true,
        secret: false,
      },
      {
        key: 'limit',
        label: 'Files per request',
        description: 'Maximum file count.',
        category: 'Limits',
        kind: 'integer',
        default: 50,
        minimum: 1,
        maximum: 100,
        secret: false,
      },
      {
        key: 'ratio',
        label: 'Retry factor',
        description: 'Retry backoff factor.',
        category: 'Limits',
        kind: 'number',
        default: 1.5,
        minimum: 1,
        maximum: 5,
        secret: false,
      },
      {
        key: 'runtime',
        label: 'Default runtime',
        description: 'Runtime offered first.',
        category: 'Site',
        kind: 'string',
        default: 'codex',
        choices: ['codex', 'claude-code'],
        secret: false,
      },
      {
        key: 'token',
        label: 'Service token',
        description: 'Credential for the upstream service.',
        category: 'Connections',
        kind: 'string',
        default: '',
        secret: true,
      },
    ],
    values: {
      title: 'Cloud Agent',
      enabled: true,
      limit: 50,
      ratio: 1.5,
      runtime: 'codex',
      token: null,
    },
    secret_configured: { token: true },
    ...over,
  };
}

function selectCategory(category: string) {
  const navigation = screen.getByRole('navigation', { name: 'Application setting categories' });
  fireEvent.click(within(navigation).getByRole('button', { name: category }));
}

function editField(label: string): HTMLElement {
  let field = screen.getByLabelText(label);
  if (!field.matches('input,select,textarea,[role="combobox"]')) {
    const group = field.closest('form')!.parentElement!;
    const edit = within(group).queryByRole('button', { name: /^Edit .* settings$/ });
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
  await screen.findByLabelText(label);
  return editField(label);
}
function reviewButton(label: string) {
  return within(editField(label).closest('form')!).getByRole('button', {
    name: /^Review .* changes$/,
  });
}
function saveField(label: string) {
  fireEvent.click(reviewButton(label));
  const dialog = screen.queryByRole('dialog', { name: 'Review changes' });
  if (dialog) fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
}
function resetField(label: string) {
  const group = editField(label).closest('form')!;
  fireEvent.click(within(group).getByLabelText(`More actions for ${label}`));
  fireEvent.click(within(group).getByRole('menuitem', { name: `Restore default for ${label}` }));
  expect(write).not.toHaveBeenCalled();
  fireEvent.click(
    within(screen.getByRole('dialog')).getByRole('button', { name: 'Restore default' }),
  );
}

function organizedSnapshot(): AgentAdminSettings {
  const fields: [
    string,
    string,
    string,
    'string' | 'boolean' | 'integer',
    string | number | boolean,
  ][] = [
    ['site.app_name', 'Appearance', 'Application name', 'string', 'Cloud Agent'],
    [
      'gateway_authorize_url',
      'Sign-in',
      'Sign-in authorization URL',
      'string',
      'https://gateway.example/authorize',
    ],
    ['trust_proxy_headers', 'Security', 'Trust forwarded client addresses', 'boolean', false],
    ['github_app_id', 'Source control', 'GitHub App ID', 'string', '123'],
    ['github_coauthor', 'Source control', 'Agent commit co-author', 'string', 'Agent'],
    ['github_request_timeout_s', 'Source control', 'GitHub request timeout', 'integer', 30],
  ];
  const definitions: AdminSettingDefinition[] = fields.map(
    ([key, category, label, kind, value]) => ({
      key,
      category,
      label,
      kind,
      default: value,
      description: '',
      secret: false,
    }),
  );
  return snapshot({
    definitions,
    values: Object.fromEntries(fields.map(([key, , , , value]) => [key, value])),
    secret_configured: {},
  });
}

beforeEach(() => {
  window.history.replaceState(null, '', window.location.pathname);
  read.mockReset().mockResolvedValue(snapshot());
  write.mockReset();
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', window.location.pathname);
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('application settings', () => {
  it('starts read-only and discards an entire group without writing', async () => {
    render(<ApplicationSettings />);
    expect(await screen.findByLabelText('Product name')).toHaveTextContent('Cloud Agent');
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Restore default/ })).not.toBeInTheDocument();
    fireEvent.change(editField('Product name'), { target: { value: 'Accidental edit' } });
    chooseOption(editField('Default runtime'), 'claude-code');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel editing Site' }));
    expect(screen.getByLabelText('Product name')).toHaveTextContent('Cloud Agent');
    expect(screen.getByLabelText('Default runtime')).toHaveTextContent('codex');
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Edit Site settings' })).toHaveFocus(),
    );
    expect(editField('Product name')).toHaveValue('Cloud Agent');
    expect(reviewButton('Product name')).toBeDisabled();
    expect(write).not.toHaveBeenCalled();
  });

  it('explains a field behind its (i), with a link to the guide section', async () => {
    read.mockResolvedValue(
      snapshot({
        definitions: snapshot().definitions.map((definition) =>
          definition.key === 'title'
            ? { ...definition, guide: 'operations.md#editing-settings' }
            : definition,
        ),
      }),
    );
    render(<ApplicationSettings />);

    await screen.findByLabelText('Product name');
    expect(screen.queryByText('Name shown in the app.')).not.toBeInTheDocument();
    const about = openAbout('Product name');
    expect(about).toHaveTextContent('Name shown in the app.');
    const link = within(about).getByRole('link', {
      name: 'Learn more about Product name (opens in a new tab)',
    });
    expect(link).toHaveAttribute(
      'href',
      'https://doc.agent.hybridinference.org/operations.html#editing-settings',
    );
    expect(link).toHaveAttribute('target', '_blank');
    expect(
      within(openAbout('Default runtime')).queryByRole('link', { name: /^Learn more/ }),
    ).not.toBeInTheDocument();
  });

  it('reviews both old and new values and writes a group only after confirmation', async () => {
    const current = snapshot();
    write.mockResolvedValue(
      snapshot({ values: { ...current.values, title: 'New app', runtime: 'claude-code' } }),
    );
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), { target: { value: 'New app' } });
    chooseOption(editField('Default runtime'), 'claude-code');
    fireEvent.submit(editField('Product name').closest('form')!);
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    // Shown outside the English page, it says it is English itself.
    expect(dialog.closest('[lang]')).toHaveAttribute('lang', 'en');
    expect(within(dialog).getByText('Cloud Agent')).toBeVisible();
    expect(within(dialog).getByText('New app')).toBeVisible();
    expect(within(dialog).getByText('codex')).toBeVisible();
    expect(within(dialog).getByText('claude-code')).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Back to editing' })).toHaveFocus();
    expect(write).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(editField('Product name')).toHaveValue('New app');
    saveField('Product name');
    await screen.findByText('Site settings saved.');
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { title: 'New app', runtime: 'claude-code' },
      1,
      expect.any(AbortSignal),
      undefined,
    );
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('applies a review only while the settings it showed are still current', async () => {
    write.mockRejectedValue(
      new APIError(
        'UNKNOWN_ERROR',
        'Settings changed after this review. Refresh the settings, check the current values, and review the changes again.',
        409,
      ),
    );
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), { target: { value: 'New app' } });
    saveField('Product name');
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Settings changed after this review.',
    );
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { title: 'New app' },
      1,
      expect.any(AbortSignal),
      undefined,
    );
    expect(screen.queryByText('Site settings saved.')).not.toBeInTheDocument();
    expect(editField('Product name')).toHaveValue('New app');
  });

  it('keeps showing what was reviewed and does not apply it once another admin saved', async () => {
    vi.useFakeTimers();
    render(<ApplicationSettings />);
    await act(async () => {});
    fireEvent.change(editField('Product name'), { target: { value: 'New app' } });
    fireEvent.click(reviewButton('Product name'));
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    read.mockResolvedValue(
      snapshot({ revision: 2, values: { ...snapshot().values, title: 'Another admin' } }),
    );
    // The page keeps reading every 30 seconds while the review is open, and shows an answer one
    // timer later.
    await act(() => vi.advanceTimersByTimeAsync(30_001));
    expect(read).toHaveBeenCalledTimes(2);
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Settings changed after this review.',
    );
    expect(within(dialog).getByText('Cloud Agent')).toBeVisible();
    expect(within(dialog).queryByText('Another admin')).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Apply changes' })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
    expect(write).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    write.mockResolvedValue(
      snapshot({ revision: 3, values: { ...snapshot().values, title: 'New app' } }),
    );
    fireEvent.click(reviewButton('Product name'));
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(within(review).getByText('Another admin')).toBeVisible();
    await act(async () => {
      fireEvent.click(within(review).getByRole('button', { name: 'Apply changes' }));
    });
    expect(screen.getByText('Site settings saved.')).toBeInTheDocument();
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { title: 'New app' },
      2,
      expect.any(AbortSignal),
      undefined,
    );
  });

  it('shows the default and lets an admin cancel a reset without losing a draft', async () => {
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), { target: { value: 'Keep this draft' } });
    fireEvent.click(screen.getByLabelText('More actions for Product name'));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Restore default for Product name' }));
    const dialog = screen.getByRole('dialog', { name: 'Restore default value?' });
    expect(within(dialog).getByText('Default value')).toBeVisible();
    expect(within(dialog).getAllByText('Cloud Agent')).toHaveLength(2);
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('Product name')).toHaveValue('Keep this draft');
    expect(screen.getByLabelText('More actions for Product name')).toHaveFocus();
    expect(write).not.toHaveBeenCalled();
  });

  it('requires explicit secret replacement and keeps the new secret out of its review', async () => {
    write.mockResolvedValue(snapshot());
    render(<ApplicationSettings />);
    await screen.findByLabelText('Product name');
    selectCategory('Connections');
    fireEvent.click(screen.getByRole('button', { name: 'Edit Connections settings' }));
    expect(screen.getByLabelText('Service token')).toHaveTextContent('Configured');
    expect(screen.queryByPlaceholderText('Enter new secret')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Replace Service token' }));
    expect(screen.getByRole('button', { name: 'Review Connections changes' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Service token'), {
      target: { value: 'new-private-token' },
    });
    fireEvent.click(reviewButton('Service token'));
    const dialog = screen.getByRole('dialog');
    expect(dialog).not.toHaveTextContent('new-private-token');
    expect(within(dialog).getByText('New secret · hidden')).toBeVisible();
    expect(write).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
    await screen.findByText('Connections settings saved.');
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { token: 'new-private-token' },
      1,
      expect.any(AbortSignal),
      undefined,
    );
    expect(screen.queryByPlaceholderText('Enter new secret')).not.toBeInTheDocument();
  });

  it('confirms clearing a configured secret and sends null only after approval', async () => {
    write.mockResolvedValue(snapshot({ secret_configured: { token: false } }));
    render(<ApplicationSettings />);
    await screen.findByLabelText('Product name');
    selectCategory('Connections');
    fireEvent.click(screen.getByRole('button', { name: 'Edit Connections settings' }));
    fireEvent.click(screen.getByLabelText('More actions for Service token'));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear Service token' }));
    const dialog = screen.getByRole('dialog', { name: 'Clear saved secret?' });
    expect(dialog).toHaveTextContent('secret will be cleared');
    expect(dialog).toHaveTextContent('may stop working');
    expect(write).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Clear secret' }));
    await screen.findByText('Service token cleared.');
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { token: null },
      1,
      expect.any(AbortSignal),
      undefined,
    );
    expect(screen.getByLabelText('Service token')).toHaveTextContent('Not configured');
  });

  it('warns before leaving with drafts in an inactive category', async () => {
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), { target: { value: 'Draft app' } });
    selectCategory('Access');
    const event = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(write).not.toHaveBeenCalled();
  });

  it('merges related categories while keeping settings from each original category', async () => {
    const categoryFields = [
      ['gateway_authorize_url', 'Sign-in', 'Sign-in authorization URL'],
      ['session_cookie_secure', 'Security', 'Require HTTPS session cookies'],
      ['github_app_id', 'Source control', 'GitHub App ID'],
      ['github_coauthor', 'Source control', 'Agent commit co-author'],
      ['attachments.max_files', 'Attachments', 'Maximum upload file count'],
      ['skills.max_selected', 'Skills', 'Maximum selected skills'],
      ['attachments.staged_retention_hours', 'Attachments', 'Abandoned upload retention (hours)'],
      ['alert_webhook_url', 'Operations', 'Alert webhook URL'],
      ['goals.stalled_after_seconds', 'Goals', 'Goal stall timeout'],
      ['pgadmin_url', 'Database tools', 'Private pgAdmin URL'],
      ['compute.cloudlab_api_url', 'Compute', 'CloudLab API URL'],
      ['default_execution_profile', 'Execution', 'New session isolation policy'],
    ];
    read.mockResolvedValue(
      snapshot({
        definitions: categoryFields.map(([key, category, label]) => ({
          key,
          category,
          label,
          description: '',
          kind: 'string',
          default: '',
          secret: false,
        })),
        values: Object.fromEntries(categoryFields.map(([key]) => [key, ''])),
        secret_configured: {},
      }),
    );
    render(<ApplicationSettings />);
    const navigation = await screen.findByRole('navigation', {
      name: 'Application setting categories',
    });
    expect(
      within(navigation)
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['General1', 'Content3', 'Integrations2', 'CloudLab1', 'Sandbox1', 'Operations4']);
    expect(screen.getByRole('heading', { name: 'Sign-in', level: 4 })).toBeVisible();
    for (const [category, labels, advanced] of [
      ['General', ['Sign-in authorization URL'], []],
      ['Integrations', ['GitHub App ID', 'Agent commit co-author'], []],
      [
        'Content',
        ['Maximum upload file count', 'Maximum selected skills'],
        ['Abandoned upload retention (hours)'],
      ],
      [
        'Operations',
        ['Alert webhook URL', 'Private pgAdmin URL'],
        ['Goal stall timeout', 'Require HTTPS session cookies'],
      ],
      ['Sandbox', ['New session isolation policy'], []],
      ['CloudLab', ['CloudLab API URL'], []],
    ] as const) {
      selectCategory(category);
      const region = screen.getByRole('region', { name: category });
      for (const label of labels) {
        expect(within(region).getByLabelText(label)).toBeVisible();
      }
      for (const label of advanced) {
        expect(within(region).getByLabelText(label)).not.toBeVisible();
      }
      if (advanced.length) fireEvent.click(within(region).getByText('Advanced'));
      for (const label of advanced) {
        expect(within(region).getByLabelText(label)).toBeVisible();
      }
    }
    selectCategory('Operations');
    expect(screen.getByRole('heading', { name: 'Session security', level: 4 })).toBeVisible();
  });

  it('shows related fields together and preserves drafts across category changes', async () => {
    read.mockResolvedValue(organizedSnapshot());
    render(<ApplicationSettings />);
    await loadedField('Application name');
    selectCategory('Integrations');
    const appId = editField('GitHub App ID');
    expect(appId).toBeVisible();
    expect(editField('Agent commit co-author')).toBeVisible();
    // The request timeout is tuning, in the same category under Advanced.
    const region = screen.getByRole('region', { name: 'Integrations' });
    fireEvent.click(within(region).getByText('Advanced'));
    const timeout = editField('GitHub request timeout');
    expect(timeout).toBeVisible();
    fireEvent.change(appId, { target: { value: '456' } });
    fireEvent.change(timeout, { target: { value: '180' } });
    selectCategory('General');
    selectCategory('Integrations');
    expect(editField('GitHub request timeout')).toBe(timeout);
    expect(timeout).toBeVisible();
    expect(timeout).toHaveValue(180);
    expect(appId).toHaveValue('456');
    expect(write).not.toHaveBeenCalled();
  });

  it('shows one category with accessible navigation and keeps other fields mounted', async () => {
    render(<ApplicationSettings />);
    const navigation = await screen.findByRole('navigation', {
      name: 'Application setting categories',
    });
    const buttons = within(navigation).getAllByRole('button');
    expect(buttons).toHaveLength(4);
    for (const [index, category] of ['Site', 'Access', 'Limits', 'Connections'].entries()) {
      const button = within(navigation).getByRole('button', { name: category });
      expect(button).toBe(buttons[index]);
      expect(within(button).getByText(String([2, 1, 2, 1][index]))).toHaveAttribute(
        'aria-hidden',
        'true',
      );
      const section = document.getElementById(button.getAttribute('aria-controls')!);
      expect(section?.tagName).toBe('SECTION');
      expect(section).toHaveAttribute('aria-labelledby');
      expect(button).toHaveAttribute('aria-pressed', index === 0 ? 'true' : 'false');
      expect(section?.hidden).toBe(index !== 0);
    }
    expect(
      within(screen.getByRole('region', { name: 'Application settings' })).getAllByRole('region'),
    ).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
    expect(screen.getByLabelText('Product name')).toHaveTextContent('Cloud Agent');
    expect(screen.queryByRole('combobox', { name: 'Registration' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Registration')).not.toBeVisible();

    selectCategory('Access');
    expect(
      within(screen.getByRole('region', { name: 'Application settings' })).getAllByRole('region'),
    ).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Access' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Site' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'Access' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Registration')).toHaveTextContent('Enabled');
    expect(screen.queryByRole('textbox', { name: 'Product name' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Product name')).not.toBeVisible();
    expect(screen.queryByText('Deployment setup')).not.toBeInTheDocument();
  });

  it('derives categories from definitions and groups uncategorized settings under General', async () => {
    const current = snapshot();
    read.mockResolvedValue({
      ...current,
      definitions: current.definitions.slice(0, 2).map((field, index) => ({
        ...field,
        category: index === 0 ? '' : 'Integration extensions',
      })),
    });
    render(<ApplicationSettings />);
    const navigation = await screen.findByRole('navigation', {
      name: 'Application setting categories',
    });
    expect(within(navigation).getAllByRole('button')).toHaveLength(2);
    expect(within(navigation).getByRole('button', { name: 'General' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByLabelText('Product name')).toBeVisible();
    selectCategory('Integration extensions');
    expect(screen.getByLabelText('Registration')).toBeVisible();
    expect(screen.getByRole('region', { name: 'Integration extensions' })).toBeVisible();
  });

  it('falls back to the first remaining category when a refresh removes the selected one', async () => {
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'Unsaved name' },
    });
    selectCategory('Limits');
    const current = snapshot();
    read.mockResolvedValue({
      ...current,
      definitions: current.definitions.filter((field) => field.category !== 'Limits'),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Limits' })).not.toBeInTheDocument(),
    );
    expect(
      within(screen.getByRole('region', { name: 'Application settings' })).getAllByRole('region'),
    ).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Site' })).toHaveAttribute('aria-pressed', 'true');
    expect(editField('Product name')).toHaveValue('Unsaved name');
  });

  it('shows the empty state without category navigation when no definitions are available', async () => {
    read.mockResolvedValue(snapshot({ definitions: [] }));
    render(<ApplicationSettings />);
    expect(await screen.findByText('No application settings are available.')).toBeVisible();
    expect(
      screen.queryByRole('navigation', { name: 'Application setting categories' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText('Deployment setup')).not.toBeInTheDocument();
  });

  it('opens and focuses an initial deep link after the definitions load', async () => {
    window.history.replaceState(null, '', '#application-setting-limit');
    render(<ApplicationSettings />);
    const input = await screen.findByLabelText('Files per request');
    await waitFor(() => expect(input).toHaveFocus());
    expect(screen.getByRole('region', { name: 'Limits' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Limits' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('reveals a changed deep link without stealing focus or changing category on refresh', async () => {
    render(<ApplicationSettings />);
    const name = await screen.findByLabelText('Product name');
    const token = screen.getByLabelText('Service token');
    const scroll = vi.fn();
    token.scrollIntoView = scroll;
    window.history.replaceState(null, '', '#application-setting-token');
    fireEvent(window, new HashChangeEvent('hashchange'));
    await waitFor(() => expect(token).toHaveFocus());
    expect(token).toBeVisible();
    expect(screen.getByRole('region', { name: 'Connections' })).toBeVisible();
    expect(scroll).toHaveBeenCalledOnce();

    selectCategory('Site');
    name.focus();
    read.mockResolvedValue(
      snapshot({ revision: 2, values: { ...snapshot().values, title: 'Another admin' } }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await waitFor(() => expect(name).toHaveTextContent('Another admin'));
    expect(name).toHaveFocus();
    expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
    expect(scroll).toHaveBeenCalledOnce();
  });

  it.each(['#application-setting-%E0%A4%A', '#application-setting-missing'])(
    'ignores an invalid or unknown deep link %s',
    async (hash) => {
      window.history.replaceState(null, '', hash);
      render(<ApplicationSettings />);
      const name = await screen.findByLabelText('Product name');
      expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
      expect(name).not.toHaveFocus();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    },
  );

  it.each(['#application-setting-%E0%A4%A'])(
    'reveals a revisited setting after navigating through %s',
    async (hash) => {
      render(<ApplicationSettings />);
      const name = await screen.findByLabelText('Product name');
      const token = screen.getByLabelText('Service token');
      const scroll = vi.fn();
      token.scrollIntoView = scroll;
      window.history.replaceState(null, '', '#application-setting-token');
      fireEvent(window, new HashChangeEvent('hashchange'));
      await waitFor(() => expect(token).toHaveFocus());
      expect(screen.getByRole('region', { name: 'Connections' })).toBeVisible();

      selectCategory('Site');
      name.focus();
      window.history.replaceState(null, '', hash);
      fireEvent(window, new HashChangeEvent('hashchange'));
      expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
      expect(name).toHaveFocus();
      expect(scroll).toHaveBeenCalledOnce();

      window.history.replaceState(null, '', '#application-setting-token');
      fireEvent(window, new HashChangeEvent('hashchange'));
      await waitFor(() => expect(token).toHaveFocus());
      expect(screen.getByRole('region', { name: 'Connections' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'Connections' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(scroll).toHaveBeenCalledTimes(2);
    },
  );

  it('prompts for missing fields and clears the prompt after they are saved', async () => {
    const required = {
      required: true,
      groups: [
        {
          key: 'site',
          label: 'Site setup',
          required: true,
          configured: false,
          needs_setup: true,
          missing: [{ key: 'title', label: 'Product name' }],
        },
      ],
      bootstrap_missing: [
        { key: 'AGENT_SETTINGS_ENCRYPTION_KEY', label: 'Settings encryption root key' },
      ],
    };
    read.mockResolvedValue(snapshot({ setup: required }));
    write.mockResolvedValue(snapshot({ setup: { ...required, required: false } }));
    render(<ApplicationSettings />);
    expect(await screen.findByText('Administrator setup required')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Product name' })).toHaveAttribute(
      'href',
      '#application-setting-title',
    );
    expect(screen.getByText(/Ask the deployment administrator/)).toHaveTextContent(
      'Settings encryption root key',
    );
    fireEvent.change(editField('Product name'), { target: { value: 'Configured' } });
    saveField('Product name');
    await screen.findByText('Site settings saved.');
    expect(screen.queryByText('Administrator setup required')).not.toBeInTheDocument();
  });

  it('passes the in-memory recovery credential only to authenticated API calls', async () => {
    write.mockResolvedValue(snapshot());
    render(<ApplicationSettings recoveryToken="test-recovery-token" />);
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'Configured' },
    });
    expect(read).toHaveBeenCalledWith(expect.any(AbortSignal), 'test-recovery-token');
    saveField('Product name');
    await waitFor(() =>
      expect(write).toHaveBeenCalledWith(
        { title: 'Configured' },
        1,
        expect.any(AbortSignal),
        'test-recovery-token',
      ),
    );
    await screen.findByText('Site settings saved.');
    selectCategory('Connections');
    editField('Service token');
    fireEvent.change(editField('Service token'), {
      target: { value: 'replacement-service-token' },
    });
    saveField('Service token');
    await waitFor(() =>
      expect(write).toHaveBeenLastCalledWith(
        { token: 'replacement-service-token' },
        1,
        expect.any(AbortSignal),
        'test-recovery-token',
      ),
    );
    await screen.findByText('Connections settings saved.');
    expect(document.body).not.toHaveTextContent('test-recovery-token');
  });

  it('reveals and focuses a missing setup field in another category', async () => {
    read.mockResolvedValue(
      snapshot({
        setup: {
          required: true,
          groups: [
            {
              key: 'connection',
              label: 'Service connection',
              required: true,
              needs_setup: true,
              missing: [{ key: 'token', label: 'Service token' }],
            },
          ],
          bootstrap_missing: [],
        },
      }),
    );
    render(<ApplicationSettings />);
    const link = await screen.findByRole('link', { name: 'Service token' });
    const input = screen.getByLabelText('Service token');
    const scroll = vi.fn();
    input.scrollIntoView = scroll;
    expect(link).toHaveAttribute('href', '#application-setting-token');
    expect(input).not.toBeVisible();
    fireEvent.click(link);
    await waitFor(() => expect(input).toHaveFocus());
    await waitFor(() => expect(window.location.hash).toBe('#application-setting-token'));
    expect(input).toBeVisible();
    expect(screen.getByRole('button', { name: 'Connections' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(
      within(screen.getByRole('region', { name: 'Application settings' })).getAllByRole('region'),
    ).toHaveLength(1);
    expect(scroll).toHaveBeenCalledWith({ block: 'center' });
  });

  it('prevents editing or resetting a pinned identity or existing credential key', async () => {
    const current = snapshot();
    read.mockResolvedValue({
      ...current,
      definitions: current.definitions.map((field) => ({ ...field, read_only: true })),
    });
    render(<ApplicationSettings />);
    expect(await screen.findByLabelText('Product name')).toHaveTextContent('Read only');
    expect(screen.getByRole('button', { name: 'Edit Site settings' })).toBeDisabled();
    selectCategory('Connections');
    expect(screen.getByLabelText('Service token')).toHaveTextContent('Read only');
    expect(screen.getByRole('button', { name: 'Edit Connections settings' })).toBeDisabled();
    expect(write).not.toHaveBeenCalled();
  });

  it('renders typed fields, category descriptions, hidden secret status, and read-only setup', async () => {
    render(<ApplicationSettings />);
    expect(await loadedField('Product name')).toHaveValue('Cloud Agent');
    expect(editField('Default runtime')).toHaveTextContent('codex');
    selectCategory('Access');
    expect(editField('Registration')).toHaveTextContent('Enabled');
    selectCategory('Limits');
    expect(editField('Retry factor')).toHaveValue(1.5);
    expect(screen.getByRole('heading', { name: 'Limits', level: 3 })).toBeInTheDocument();
    selectCategory('Connections');
    editField('Service token');
    expect(editField('Service token')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Review Connections changes' })).toBeDisabled();
  });

  it('writes false, fractional numbers, and strings without changing unrelated settings', async () => {
    write.mockResolvedValue(snapshot({ values: { ...snapshot().values, enabled: false } }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Access');
    chooseOption(editField('Registration'), 'Disabled');
    saveField('Registration');
    await waitFor(() =>
      expect(write).toHaveBeenCalledWith({ enabled: false }, 1, expect.any(AbortSignal), undefined),
    );
    expect(await screen.findByText('Access settings saved.')).toBeInTheDocument();
    selectCategory('Limits');
    fireEvent.change(editField('Retry factor'), { target: { value: '2.75' } });
    write.mockResolvedValue(snapshot({ values: { ...snapshot().values, ratio: 2.75 } }));
    saveField('Retry factor');
    await waitFor(() =>
      expect(write).toHaveBeenLastCalledWith(
        { ratio: 2.75 },
        1,
        expect.any(AbortSignal),
        undefined,
      ),
    );
    await screen.findByText('Limits settings saved.');
    selectCategory('Site');
    fireEvent.change(editField('Product name'), { target: { value: '' } });
    write.mockResolvedValue(snapshot({ values: { ...snapshot().values, title: '' } }));
    saveField('Product name');
    await waitFor(() =>
      expect(write).toHaveBeenLastCalledWith({ title: '' }, 1, expect.any(AbortSignal), undefined),
    );
  });

  it('validates integer bounds before saving', async () => {
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Limits');
    const input = editField('Files per request');
    for (const [raw, error] of [
      ['1.5', 'Enter a whole number.'],
      ['0', 'Enter a value of at least 1.'],
      ['101', 'Enter a value no greater than 100.'],
      ['', 'Enter a number.'],
    ]) {
      fireEvent.change(input, { target: { value: raw } });
      saveField('Files per request');
      expect(screen.getByRole('alert')).toHaveTextContent(error);
    }
    expect(write).not.toHaveBeenCalled();
  });

  it('starts a text that may be long with several lines, and leaves a secret on one', async () => {
    const saved = snapshot();
    const limits: Record<string, number> = { token: 131072, title: 50_000 };
    read.mockResolvedValue({
      ...saved,
      definitions: saved.definitions.map((definition) =>
        definition.kind === 'string'
          ? { ...definition, maximum_length: limits[definition.key] ?? 4096 }
          : definition,
      ),
    });
    render(<ApplicationSettings />);
    expect((await loadedField('Product name')).tagName).toBe('TEXTAREA');
    const toggle = screen.getByLabelText('Use multiple lines for Product name');
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    expect(editField('Product name').tagName).toBe('INPUT');
    fireEvent.click(toggle);
    fireEvent.change(editField('Product name'), { target: { value: 'One\nTwo' } });
    // One line would drop the break.
    expect(toggle).toBeDisabled();
    expect(toggle).toBeChecked();
    selectCategory('Connections');
    editField('Service token');
    expect(editField('Service token').tagName).toBe('INPUT');
  });

  it.each([4096, undefined])('starts a text on one line with a limit of %s', async (limit) => {
    const saved = snapshot();
    const definitions = saved.definitions.map((field) => ({ ...field, maximum_length: limit }));
    read.mockResolvedValue({ ...saved, definitions });
    render(<ApplicationSettings />);
    expect((await loadedField('Product name')).tagName).toBe('INPUT');
  });

  it('writes multiline secrets once and clears their draft after saving', async () => {
    write.mockResolvedValue(snapshot());
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Connections');
    editField('Service token');
    fireEvent.click(editField('Use multiple lines for Service token'));
    const input = editField('Service token');
    const secret = 'private-key-line-1\nprivate-key-line-2';
    fireEvent.change(input, { target: { value: secret } });
    saveField('Service token');
    await waitFor(() =>
      expect(write).toHaveBeenCalledWith({ token: secret }, 1, expect.any(AbortSignal), undefined),
    );
    await screen.findByText('Connections settings saved.');
    expect(screen.getByLabelText('Service token')).toHaveTextContent('Configured');
    expect(screen.queryByText(secret)).not.toBeInTheDocument();
  });

  it('preserves drafts, multiline controls, and field errors while saving another category', async () => {
    write.mockResolvedValue(snapshot({ values: { ...snapshot().values, enabled: false } }));
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'Unsaved name' },
    });
    selectCategory('Connections');
    editField('Service token');
    fireEvent.click(screen.getByRole('checkbox', { name: 'Use multiple lines for Service token' }));
    const secretInput = editField('Service token');
    const secret = 'private-key-line-1\nprivate-key-line-2';
    fireEvent.change(secretInput, { target: { value: secret } });
    expect(secretInput.tagName).toBe('TEXTAREA');

    selectCategory('Limits');
    fireEvent.change(editField('Files per request'), {
      target: { value: '101' },
    });
    saveField('Files per request');
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a value no greater than 100.');

    selectCategory('Access');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    chooseOption(editField('Registration'), 'Disabled');
    saveField('Registration');
    await screen.findByText('Access settings saved.');
    expect(write).toHaveBeenCalledExactlyOnceWith(
      { enabled: false },
      1,
      expect.any(AbortSignal),
      undefined,
    );

    selectCategory('Limits');
    expect(editField('Files per request')).toHaveValue(101);
    expect(editField('Files per request')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a value no greater than 100.');
    selectCategory('Site');
    expect(editField('Product name')).toHaveValue('Unsaved name');
    selectCategory('Connections');
    editField('Service token');
    expect(editField('Service token')).toBe(secretInput);
    expect(secretInput).toHaveValue(secret);
    expect(
      screen.getByRole('checkbox', { name: 'Use multiple lines for Service token' }),
    ).toBeChecked();
    expect(reviewButton('Service token')).toBeEnabled();
  });

  it('resets to the built-in default using null and preserves drafts in other rows', async () => {
    write.mockResolvedValue(snapshot());
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'Unsaved name' },
    });
    selectCategory('Limits');
    fireEvent.change(editField('Files per request'), { target: { value: '70' } });
    resetField('Files per request');
    await waitFor(() =>
      expect(write).toHaveBeenCalledWith({ limit: null }, 1, expect.any(AbortSignal), undefined),
    );
    await screen.findByText('Files per request restored to its default.');
    expect(editField('Files per request')).toHaveValue(50);
    selectCategory('Site');
    expect(editField('Product name')).toHaveValue('Unsaved name');
  });

  it('keeps edits during refresh while updating pristine fields', async () => {
    render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'My draft' },
    });
    selectCategory('Limits');
    read.mockResolvedValue(
      snapshot({
        revision: 2,
        values: { ...snapshot().values, title: 'Another admin', limit: 80 },
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await waitFor(() => expect(editField('Files per request')).toHaveValue(80));
    expect(screen.getByRole('button', { name: 'Limits' })).toHaveAttribute('aria-pressed', 'true');
    selectCategory('Site');
    expect(editField('Product name')).toHaveValue('My draft');
  });

  it('ignores a read started before a save completes', async () => {
    const pending = deferred<AgentAdminSettings>();
    render(<ApplicationSettings />);
    await loadedField('Product name');
    read.mockReturnValueOnce(pending.promise);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    const readSignal = read.mock.calls[1][0]!;
    write.mockResolvedValue(
      snapshot({ revision: 2, values: { ...snapshot().values, title: 'Saved name' } }),
    );
    fireEvent.change(editField('Product name'), { target: { value: 'Saved name' } });
    saveField('Product name');
    await screen.findByText('Site settings saved.');
    expect(readSignal.aborted).toBe(true);
    await act(async () => pending.resolve(snapshot()));
    expect(editField('Product name')).toHaveValue('Saved name');
  });

  it('retries an initial failure and preserves edits after a failed write', async () => {
    read.mockRejectedValueOnce(new Error('Settings temporarily unavailable'));
    render(<ApplicationSettings />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Settings temporarily unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry application settings' }));
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'My draft' },
    });
    write.mockRejectedValue(new Error('Write failed'));
    saveField('Product name');
    expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent(
      'Write failed',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Back to editing' }));
    expect(editField('Product name')).toHaveValue('My draft');
  });

  it('keeps a refused save in its review, then at the field it names, through refreshes', async () => {
    vi.useFakeTimers();
    const refusal = 'Invalid value for Product name (title). Use at most 20 characters.';
    write.mockRejectedValue(new APIError('invalid_setting', refusal, 422, { setting: 'title' }));
    render(<ApplicationSettings />);
    await act(async () => {});
    fireEvent.change(editField('Product name'), { target: { value: 'status page please' } });
    fireEvent.click(reviewButton('Product name'));
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Apply changes' }));
    });
    expect(screen.getAllByRole('alert')).toEqual([within(dialog).getByRole('alert')]);
    expect(within(dialog).getByRole('alert')).toHaveTextContent(refusal);
    expect(
      screen.queryByRole('button', { name: 'Retry application settings' }),
    ).not.toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    const field = editField('Product name');
    expect(field).toHaveFocus();
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(field).toHaveAccessibleDescription(expect.stringContaining(refusal));
    // The page reads the settings every 30 seconds, and a successful read keeps it.
    await act(async () => {
      vi.advanceTimersByTime(30_000);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('alert')).toHaveTextContent(refusal);
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(
      screen.queryByRole('button', { name: 'Retry application settings' }),
    ).not.toBeInTheDocument();
    // A review opened and left does not answer it.
    fireEvent.click(reviewButton('Product name'));
    const again = screen.getByRole('dialog', { name: 'Review changes' });
    expect(within(again).queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(within(again).getByRole('button', { name: 'Back to editing' }));
    expect(field).toHaveAttribute('aria-invalid', 'true');
    fireEvent.change(field, { target: { value: 'Status' } });
    expect(field).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says a refusal that names no field above its group, and offers Retry only for a failed read', async () => {
    const refusal = 'Files per request cannot exceed Files per upload';
    write.mockRejectedValue(new APIError('UNKNOWN_ERROR', refusal, 422));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Limits');
    fireEvent.change(editField('Files per request'), { target: { value: '70' } });
    saveField('Files per request');
    const dialog = screen.getByRole('dialog', { name: 'Review changes' });
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(refusal);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    const group = screen.getByRole('form', { name: 'Limits' });
    expect(within(group).getByRole('alert')).toHaveTextContent(refusal);
    expect(editField('Files per request')).toHaveAttribute('aria-invalid', 'false');
    expect(
      screen.queryByRole('button', { name: 'Retry application settings' }),
    ).not.toBeInTheDocument();

    read.mockRejectedValueOnce(new Error('Settings temporarily unavailable'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    const retry = await screen.findByRole('button', { name: 'Retry application settings' });
    expect(retry.closest('[role="alert"]')).toHaveTextContent('Settings temporarily unavailable');
    fireEvent.click(retry);
    await waitFor(() => expect(retry).not.toBeInTheDocument());
    expect(within(group).getByRole('alert')).toHaveTextContent(refusal);
    expect(write).toHaveBeenCalledOnce();
  });

  it('lands a refused secret clear on the secret, which says why', async () => {
    const refusal = 'Service token is required while the upstream service is on.';
    write.mockRejectedValue(new APIError('invalid_setting', refusal, 422, { setting: 'token' }));
    render(<ApplicationSettings />);
    await screen.findByLabelText('Product name');
    selectCategory('Connections');
    fireEvent.click(screen.getByRole('button', { name: 'Edit Connections settings' }));
    fireEvent.click(screen.getByLabelText('More actions for Service token'));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear Service token' }));
    const dialog = screen.getByRole('dialog', { name: 'Clear saved secret?' });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole('button', { name: 'Clear secret' }));
    });
    expect(within(dialog).getByRole('alert')).toHaveTextContent(refusal);
    // The secret shows no input until it is replaced: Cancel lands on its value.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    const secret = screen.getByLabelText('Service token');
    expect(secret).toHaveTextContent('Configured');
    expect(secret).toHaveFocus();
    expect(secret).toHaveAccessibleDescription(expect.stringContaining(refusal));
  });

  it('hides fields and stops reading after admin access is revoked', async () => {
    vi.useFakeTimers();
    const denied = vi.fn();
    render(<ApplicationSettings onAccessDenied={denied} />);
    await act(async () => {});
    expect(screen.getByLabelText('Product name')).toBeInTheDocument();
    selectCategory('Connections');
    const cause = new APIError('FORBIDDEN', 'Admin access revoked', 403);
    read.mockRejectedValueOnce(cause);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    });
    expect(screen.getByRole('alert')).toHaveTextContent('Admin access required');
    expect(denied).toHaveBeenCalledWith(cause);
    expect(screen.queryByLabelText('Service token')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Product name')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('navigation', { name: 'Application setting categories' }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Refresh settings' })).not.toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(90_000);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(write).not.toHaveBeenCalled();
  });

  it('aborts an outstanding save on unmount', async () => {
    const pending = deferred<AgentAdminSettings>();
    write.mockReturnValue(pending.promise);
    const view = render(<ApplicationSettings />);
    fireEvent.change(await loadedField('Product name'), {
      target: { value: 'My draft' },
    });
    saveField('Product name');
    const signal = write.mock.calls[0][2]!;
    view.unmount();
    expect(signal.aborted).toBe(true);
    await act(async () => pending.resolve(snapshot()));
  });
});
