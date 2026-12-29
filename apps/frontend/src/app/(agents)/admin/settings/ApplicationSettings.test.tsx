// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentAdminSettings,
  setAgentAdminSettings,
  type AdminSettingDefinition,
  type AgentAdminSettings,
} from '@/lib/api/adminSettings';
import { APIError } from '@/lib/utils/errors';

import { appQueryClient } from '@/lib/query/appQueryClient';

import { openAbout } from '../aboutTestFixtures';
import { adminSettingsQuery } from '../adminReads';
import ApplicationSettings from './ApplicationSettings';
import { ToastProvider } from '@/components/providers/ToastProvider';
import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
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

const shownCategories = () =>
  [...document.querySelectorAll<HTMLElement>('[id^="application-settings-category-"]')].filter(
    ({ tagName, hidden }) => tagName === 'SECTION' && !hidden,
  );
const loadedField = (label: string) => screen.findByLabelText(label);
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

async function save() {
  saveIn(await openReview());
}
const sent = () => write.mock.calls.map(([values, revision]) => [values, revision]);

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
  act(() => toast.remove());
  cleanup();
  window.history.replaceState(null, '', window.location.pathname);
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('application settings', () => {
  it('has every control ready, and takes all changes back with one Discard', async () => {
    render(<ApplicationSettings />);
    expect(await loadedField('Product name')).toHaveValue('Cloud Agent');
    expect(screen.queryByRole('button', { name: /^Edit / })).not.toBeInTheDocument();
    expect(saveBar()).toHaveAttribute('inert');
    type('Product name', 'Accidental edit');
    selectCategory('Limits');
    type('Files per request', '70');
    expect(saveBar()).toHaveTextContent('2 unsaved changesSite, Limits');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    expect(screen.getByLabelText('Product name')).toHaveValue('Cloud Agent');
    expect(screen.getByLabelText('Files per request')).toHaveValue('50');
    expect(saveBar()).toHaveAttribute('inert');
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

  it('saves the changes of all categories in one review, and takes them back with Undo', async () => {
    const current = snapshot();
    write.mockImplementation(async (values, revision) => ({
      ...current,
      revision: revision! + 1,
      values: { ...current.values, ...(values as AgentAdminSettings['values']) },
    }));
    render(
      <>
        <ToastProvider />
        <ApplicationSettings />
      </>,
    );
    await loadedField('Product name');
    type('Product name', 'New app');
    chooseOption(screen.getByLabelText('Default runtime'), 'claude-code');
    selectCategory('Access');
    fireEvent.click(screen.getByRole('switch', { name: 'Registration' }));
    const dialog = await openReview();
    // Shown outside the English page, it says it is English itself.
    expect(dialog.closest('[lang]')).toHaveAttribute('lang', 'en');
    expect(dialog).toHaveAccessibleName('Review 3 changes');
    expect(
      within(dialog)
        .getAllByRole('listitem')
        .map((row) => row.textContent),
    ).toEqual([
      expect.stringMatching(/^Site.*Product name.*Cloud Agent.*New app/),
      expect.stringMatching(/^Site.*Default runtime.*codex.*claude-code/),
      expect.stringMatching(/^Access.*Registration.*On.*Off/),
    ]);
    // Today's save takes no note.
    expect(within(dialog).queryByRole('textbox')).not.toBeInTheDocument();
    expect(write).not.toHaveBeenCalled();
    saveIn(dialog);
    await screen.findByText('3 settings saved');
    expect(sent()).toEqual([[{ title: 'New app', runtime: 'claude-code', enabled: false }, 1]]);
    expect(screen.getByLabelText('Product name')).toHaveValue('New app');
    expect(saveBar()).toHaveAttribute('inert');

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText('Changed back');
    // These were the defaults, which is what they are again.
    expect(sent()[1]).toEqual([{ title: null, runtime: null, enabled: null }, 2]);
  });

  it('asks before saving over a setting that somebody else changed since', async () => {
    const now = snapshot({ revision: 5, values: { ...snapshot().values, title: 'Another admin' } });
    write.mockRejectedValueOnce(
      new APIError('UNKNOWN_ERROR', 'Settings changed after this review.', 409),
    );
    write.mockResolvedValue({ ...now, revision: 6 });
    render(<ApplicationSettings />);
    await loadedField('Product name');
    type('Product name', 'New app');
    read.mockResolvedValue(now);
    const dialog = await openReview();
    saveIn(dialog);
    expect(
      await within(dialog).findByText('This was changed to Another admin meanwhile.'),
    ).toBeVisible();
    expect(sent()).toEqual([[{ title: 'New app' }, 1]]);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep mine' }));
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(sent()[1]).toEqual([{ title: 'New app' }, 5]);
  });

  it('saves without a question when somebody else changed another setting', async () => {
    const now = snapshot({ revision: 5, values: { ...snapshot().values, limit: 80 } });
    write.mockRejectedValueOnce(
      new APIError('UNKNOWN_ERROR', 'Settings changed after this review.', 409),
    );
    write.mockResolvedValue({ ...now, revision: 6 });
    render(<ApplicationSettings />);
    await loadedField('Product name');
    type('Product name', 'New app');
    read.mockResolvedValue(now);
    const dialog = await openReview();
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(sent().map(([, revision]) => revision)).toEqual([1, 5]);
  });

  it('asks in the open review once the page has read what somebody else saved', async () => {
    vi.useFakeTimers();
    render(<ApplicationSettings />);
    await act(async () => {});
    type('Product name', 'New app');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    const dialog = screen.getByRole('dialog', { name: 'Review 1 change' });
    expect(within(dialog).queryByText(/meanwhile/)).not.toBeInTheDocument();
    read.mockResolvedValue(
      snapshot({ revision: 2, values: { ...snapshot().values, title: 'Another admin' } }),
    );
    // The page keeps reading every 30 seconds while the review is open.
    await act(() => vi.advanceTimersByTimeAsync(30_001));
    expect(within(dialog).getByText('This was changed to Another admin meanwhile.')).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(write).not.toHaveBeenCalled();
  });

  it('goes back to a default through the review, from the info icon', async () => {
    read.mockResolvedValue(snapshot({ values: { ...snapshot().values, limit: 70 } }));
    write.mockResolvedValue(snapshot({ revision: 2 }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Limits');
    const about = openAbout('Files per request');
    expect(about).toHaveTextContent('Default50');
    expect(about).toHaveTextContent('Allowed1 to 100');
    fireEvent.click(within(about).getByRole('button', { name: 'Use default' }));
    expect(screen.getByLabelText('Files per request')).toHaveValue('50');
    expect(write).not.toHaveBeenCalled();
    await save();
    await waitFor(() => expect(sent()).toEqual([[{ limit: null }, 1]]));
    await waitFor(() => expect(saveBar()).toHaveAttribute('inert'));
  });

  it('replaces a secret, which no review shows, and forgets what was typed', async () => {
    write.mockResolvedValue(snapshot({ revision: 2 }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Connections');
    expect(screen.getByText('Set')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Replace Service token' }));
    expect(saveBar()).toHaveAttribute('inert');
    const secret = 'private-key-line-1\nprivate-key-line-2';
    // A key of several lines is pasted.
    fireEvent.paste(screen.getByLabelText('Service token'), {
      clipboardData: { getData: () => secret },
    });
    const dialog = await openReview();
    expect(within(dialog).getByText('New value')).toBeVisible();
    expect(dialog).not.toHaveTextContent('private-key');
    saveIn(dialog);
    await waitFor(() => expect(sent()).toEqual([[{ token: secret }, 1]]));
    expect(await screen.findByRole('button', { name: 'Replace Service token' })).toBeVisible();
    expect(document.body).not.toHaveTextContent('private-key');
  });

  it('removes a secret only after a review that says what may stop', async () => {
    write.mockResolvedValue(snapshot({ revision: 2, secret_configured: { token: false } }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Connections');
    const about = openAbout('Service token');
    expect(about).toHaveTextContent('Credential for the upstream service.');
    fireEvent.click(within(about).getByRole('button', { name: 'Remove' }));
    const dialog = await openReview();
    expect(within(dialog).getByText('Removed')).toBeVisible();
    expect(dialog).toHaveTextContent('Features that use it may stop working');
    expect(write).not.toHaveBeenCalled();
    saveIn(dialog);
    await waitFor(() => expect(sent()).toEqual([[{ token: null }, 1]]));
    expect(await screen.findByRole('button', { name: 'Add Service token' })).toBeVisible();
  });

  it('warns before leaving with drafts in an inactive category', async () => {
    render(<ApplicationSettings />);
    await loadedField('Product name');
    type('Product name', 'Draft app');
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
      for (const folded of within(region).queryAllByText('All at default')) {
        fireEvent.click(folded);
      }
      for (const label of advanced) {
        expect(within(region).getByLabelText(label)).toBeVisible();
      }
    }
    selectCategory('Operations');
    expect(screen.getByText('Session security')).toBeVisible();
  });

  it('shows related fields together and keeps drafts across category changes', async () => {
    read.mockResolvedValue(organizedSnapshot());
    render(<ApplicationSettings />);
    await loadedField('Application name');
    selectCategory('Integrations');
    const appId = screen.getByLabelText('GitHub App ID');
    expect(appId).toBeVisible();
    expect(screen.getByLabelText('Agent commit co-author')).toBeVisible();
    // The request timeout is tuning, in the same category under Advanced.
    const region = screen.getByRole('region', { name: 'Integrations' });
    const timeout = screen.getByLabelText('GitHub request timeout');
    expect(timeout).not.toBeVisible();
    fireEvent.click(within(region).getByText('All at default'));
    expect(timeout).toBeVisible();
    type('GitHub App ID', '456');
    type('GitHub request timeout', '180');
    selectCategory('General');
    selectCategory('Integrations');
    expect(screen.getByLabelText('GitHub request timeout')).toBe(timeout);
    expect(timeout).toBeVisible();
    expect(timeout).toHaveValue('180');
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
    expect(shownCategories()).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
    expect(screen.getByLabelText('Product name')).toHaveValue('Cloud Agent');
    expect(screen.getByLabelText('Registration')).not.toBeVisible();

    selectCategory('Access');
    expect(shownCategories()).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Access' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Site' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'Access' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('switch', { name: 'Registration' })).toBeChecked();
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
    await loadedField('Product name');
    type('Product name', 'Unsaved name');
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
    expect(shownCategories()).toHaveLength(1);
    expect(screen.getByRole('region', { name: 'Site' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Site' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Product name')).toHaveValue('Unsaved name');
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
    await waitFor(() => expect(name).toHaveValue('Another admin'));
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
    expect(screen.getByLabelText('Product name')).toHaveAccessibleDescription('Not set up');
    type('Product name', 'Configured');
    await save();
    await waitFor(() =>
      expect(screen.queryByText('Administrator setup required')).not.toBeInTheDocument(),
    );
  });

  it('passes the in-memory recovery credential only to authenticated API calls', async () => {
    write.mockImplementation(async (_values, revision) => snapshot({ revision: revision! + 1 }));
    render(<ApplicationSettings recoveryToken="test-recovery-token" />);
    await loadedField('Product name');
    expect(read).toHaveBeenCalledWith(expect.any(AbortSignal), 'test-recovery-token');
    type('Product name', 'Configured');
    selectCategory('Connections');
    fireEvent.click(screen.getByRole('button', { name: 'Replace Service token' }));
    type('Service token', 'replacement-service-token');
    await save();
    await waitFor(() =>
      expect(write).toHaveBeenCalledExactlyOnceWith(
        { title: 'Configured', token: 'replacement-service-token' },
        1,
        expect.any(AbortSignal),
        'test-recovery-token',
      ),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(document.body).not.toHaveTextContent('test-recovery-token');
  });

  it('sends nothing more with a recovery credential once setup is locked', async () => {
    write.mockResolvedValue(snapshot({ revision: 2 }));
    const page = (open: boolean) => (
      <>
        <ToastProvider />
        {open && <ApplicationSettings recoveryToken="test-recovery-token" />}
      </>
    );
    const view = render(page(true));
    await loadedField('Product name');
    type('Product name', 'Configured');
    await save();
    await screen.findByText('1 setting saved');
    view.rerender(page(false));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    expect(await screen.findByText('Not changed back. Setup is locked.')).toBeVisible();
    expect(write).toHaveBeenCalledOnce();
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
    expect(shownCategories()).toHaveLength(1);
    expect(scroll).toHaveBeenCalledWith({ block: 'center' });
  });

  it('gives a setting that is fixed here its value, its reason and no control', async () => {
    const current = snapshot();
    read.mockResolvedValue({
      ...current,
      definitions: current.definitions.map((field) => ({ ...field, read_only: true })),
    });
    render(<ApplicationSettings />);
    const name = await loadedField('Product name');
    expect(name).toHaveTextContent('Cloud Agent');
    expect(name).toHaveAccessibleDescription('Set by the deployment');
    expect(
      within(openAbout('Product name')).queryByRole('button', { name: 'Use default' }),
    ).not.toBeInTheDocument();
    selectCategory('Connections');
    const token = screen.getByLabelText('Service token');
    expect(token).toHaveTextContent('Set');
    expect(token).toHaveAccessibleDescription('Cannot be replaced');
    expect(screen.queryByRole('button', { name: 'Replace Service token' })).not.toBeInTheDocument();
    expect(
      within(openAbout('Service token')).queryByRole('button', { name: 'Remove' }),
    ).not.toBeInTheDocument();
  });

  it('sends only what changed: off, a fraction, an empty text', async () => {
    write.mockResolvedValue(snapshot({ revision: 2 }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    type('Product name', '');
    selectCategory('Access');
    fireEvent.click(screen.getByRole('switch', { name: 'Registration' }));
    selectCategory('Limits');
    type('Retry factor', '2.75');
    await save();
    await waitFor(() => expect(sent()).toEqual([[{ title: '', enabled: false, ratio: 2.75 }, 1]]));
  });

  it('opens no review while a number is not allowed', async () => {
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Limits');
    const input = screen.getByLabelText('Files per request');
    for (const [raw, error] of [
      ['1.5', 'Enter a whole number.'],
      ['0', 'Between 1 and 100.'],
      ['101', 'Between 1 and 100.'],
      ['', 'Enter a number.'],
    ]) {
      fireEvent.change(input, { target: { value: raw } });
      expect(screen.getByRole('alert')).toHaveTextContent(error);
      fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    }
    expect(input).toHaveFocus();
    expect(write).not.toHaveBeenCalled();
  });

  it('gives a text that may be long several lines', async () => {
    const saved = snapshot();
    const limits: Record<string, number> = { token: 131072, title: 50_000 };
    const definitions = saved.definitions.map((field) =>
      field.kind === 'string' ? { ...field, maximum_length: limits[field.key] ?? 4096 } : field,
    );
    read.mockResolvedValue({ ...saved, definitions });
    render(<ApplicationSettings />);
    expect((await loadedField('Product name')).tagName).toBe('TEXTAREA');
    selectCategory('Connections');
    fireEvent.click(screen.getByRole('button', { name: 'Replace Service token' }));
    expect(screen.getByLabelText('Service token').tagName).toBe('INPUT');
  });

  it('keeps edits during a refresh and updates the other settings', async () => {
    render(<ApplicationSettings />);
    await loadedField('Product name');
    type('Product name', 'My draft');
    selectCategory('Limits');
    read.mockResolvedValue(
      snapshot({
        revision: 2,
        values: { ...snapshot().values, title: 'Another admin', limit: 80 },
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await waitFor(() => expect(screen.getByLabelText('Files per request')).toHaveValue('80'));
    expect(screen.getByRole('button', { name: 'Limits' })).toHaveAttribute('aria-pressed', 'true');
    selectCategory('Site');
    expect(screen.getByLabelText('Product name')).toHaveValue('My draft');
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
    type('Product name', 'Saved name');
    await save();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(readSignal.aborted).toBe(true);
    await act(async () => pending.resolve(snapshot()));
    expect(screen.getByLabelText('Product name')).toHaveValue('Saved name');
    expect(saveBar()).toHaveAttribute('inert');
  });

  it('joins a read that another view began after a save dropped its own', async () => {
    read.mockResolvedValueOnce(snapshot());
    write.mockResolvedValue(snapshot({ revision: 2 }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    read.mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    type('Product name', 'Lab Agent');
    await save();
    await waitFor(() => expect(saveBar()).toHaveAttribute('inert'));

    const elsewhere = { ...adminSettingsQuery(undefined), staleTime: 0 };
    void appQueryClient.query(elsewhere).catch(() => undefined);
    await waitFor(() => expect(read).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('retries an initial failure, and keeps the edits of a save that was not sent', async () => {
    read.mockRejectedValueOnce(new Error('Settings temporarily unavailable'));
    render(<ApplicationSettings />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Settings temporarily unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry application settings' }));
    await loadedField('Product name');
    type('Product name', 'My draft');
    write.mockRejectedValue(new Error('Write failed'));
    await save();
    const dialog = screen.getByRole('dialog');
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Write failed');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('Product name')).toHaveValue('My draft');
  });

  it('shows a refused value in its review, then at its field until it is changed', async () => {
    const refusal = 'Invalid value for Product name (title). Use at most 20 characters.';
    write.mockRejectedValue(new APIError('invalid_setting', refusal, 422, { setting: 'title' }));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    type('Product name', 'status page please');
    selectCategory('Limits');
    type('Files per request', '70');
    await save();
    const dialog = screen.getByRole('dialog', { name: 'Review 2 changes' });
    const said = await within(dialog).findByRole('alert');
    expect(said).toHaveTextContent(refusal);
    expect(said.closest('li')).toHaveTextContent('Product name');

    // Closing the review goes to the field, in its own category.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    const field = screen.getByLabelText('Product name');
    await waitFor(() => expect(field).toHaveFocus());
    expect(field).toBeVisible();
    expect(field).toBeInvalid();
    expect(field).toHaveAccessibleDescription(expect.stringContaining(refusal));
    // The page goes on reading the settings, which answers nothing.
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('alert')).toHaveTextContent(refusal);
    type('Product name', 'Status');
    expect(field).toBeValid();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says a refusal that names no setting over the review, and Retry only for a failed read', async () => {
    const refusal = 'Files per request cannot exceed Files per upload';
    write.mockRejectedValue(new APIError('UNKNOWN_ERROR', refusal, 422));
    render(<ApplicationSettings />);
    await loadedField('Product name');
    selectCategory('Limits');
    type('Files per request', '70');
    await save();
    const dialog = screen.getByRole('dialog', { name: 'Review 1 change' });
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(refusal);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('Files per request')).toBeValid();
    expect(
      screen.queryByRole('button', { name: 'Retry application settings' }),
    ).not.toBeInTheDocument();
    // Nothing has been sent from the review that is opened again.
    expect(within(await openReview()).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says that a refresh failed under the settings it leaves', async () => {
    render(<ApplicationSettings />);
    await loadedField('Product name');
    read.mockRejectedValueOnce(new Error('Settings temporarily unavailable'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh settings' }));
    const again = await screen.findByRole('button', { name: 'Try again' });
    expect(again.closest('[role="status"]')).toHaveTextContent(
      /^Could not refresh\. Showing \d\d:\d\d\.Settings temporarily unavailable/,
    );
    expect(screen.getByLabelText('Product name')).toHaveValue('Cloud Agent');
    fireEvent.click(again);
    await waitFor(() => expect(again).not.toBeInTheDocument());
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
});
