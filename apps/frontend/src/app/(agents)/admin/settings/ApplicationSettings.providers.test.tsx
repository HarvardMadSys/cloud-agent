// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';
import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';

import { openAbout } from '../aboutTestFixtures';
import ApplicationSettings from './ApplicationSettings';
import { accountProviderSnapshot } from './settingsTestFixtures';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));

type Values = Record<string, string | number | boolean>;

const read = vi.mocked(getAgentAdminSettings);
const write = vi.mocked(setAgentAdminSettings);

const SMTP = ['accounts.smtp_host', 'accounts.smtp_password', 'accounts.smtp_from'];
const SES = [
  'accounts.tencent_ses_region',
  'accounts.tencent_ses_from_email',
  'accounts.tencent_ses_template_verification',
];
const SMS = ['accounts.sms_provider', 'accounts.sms_code_ttl_s'];
const TENCENT_SMS = ['accounts.tencent_sms_app_id', 'accounts.tencent_sms_template_id'];
const CREDENTIALS = ['accounts.tencent_secret_id', 'accounts.tencent_secret_key'];
const ALWAYS = [
  'accounts.signup_enabled',
  'accounts.email_provider',
  'accounts.sms_enabled',
  'accounts.turnstile_site_key',
];
const ALL = [...ALWAYS, ...SMTP, ...SES, ...SMS, ...TENCENT_SMS, ...CREDENTIALS];

function field(key: string): HTMLElement | null {
  return document.getElementById(`application-setting-${key}`);
}

function shownKeys(): string[] {
  return ALL.filter((key) => field(key) !== null);
}

function chooseProvider(name: string) {
  chooseOption(field('accounts.email_provider')!, name);
}

async function save() {
  saveIn(await openReview());
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
}

function categoryCount(category: string): string | null {
  const navigation = screen.getByRole('navigation', { name: 'Application setting categories' });
  return within(navigation)
    .getByRole('button', { name: category })
    .querySelector('[aria-hidden="true"]')!.textContent;
}

async function renderWith(values: Values) {
  read.mockResolvedValue(accountProviderSnapshot(values));
  render(<ApplicationSettings />);
  await screen.findByRole('heading', { name: 'Account email' });
}

beforeEach(() => {
  window.history.replaceState(null, '', window.location.pathname);
  read.mockReset();
  write.mockReset();
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', window.location.pathname);
});

describe('provider-aware application settings', () => {
  it.each<{ case: string; values: Values; shown: string[] }>([
    {
      case: 'Tencent SES mail',
      values: { 'accounts.email_provider': 'tencent_ses' },
      shown: [...SES, ...CREDENTIALS],
    },
    {
      case: 'phone sign-in on with Tencent',
      values: { 'accounts.sms_enabled': true, 'accounts.sms_provider': 'tencent' },
      shown: [...SMTP, ...SMS, ...TENCENT_SMS, ...CREDENTIALS],
    },
    {
      case: 'phone sign-in off with saved Tencent values',
      values: {
        'accounts.sms_provider': 'tencent',
        'accounts.tencent_sms_app_id': '1400000000',
      },
      shown: SMTP,
    },
  ])('renders and counts only the fields that apply with $case', async ({ values, shown }) => {
    await renderWith(values);
    const expected = [...ALWAYS, ...shown];
    expect(shownKeys().sort()).toEqual(expected.sort());
    expect(categoryCount('Accounts')).toBe(String(expected.length));
    const credentials = screen.queryByRole('heading', { name: 'Tencent Cloud credentials' });
    if (shown.includes(CREDENTIALS[0])) expect(credentials).toBeVisible();
    else expect(credentials).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Captcha' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Sign-up and approval' })).toBeVisible();
  });

  it('shows the fields of the provider being chosen, and saves nothing of the other', async () => {
    await renderWith({ 'accounts.smtp_host': 'smtp.example.org' });
    fireEvent.change(field('accounts.smtp_host')!, { target: { value: 'draft.example.org' } });
    chooseProvider('Tencent SES');

    expect(field('accounts.smtp_host')).toBeNull();
    expect(field('accounts.tencent_ses_from_email')).toBeInTheDocument();
    // The shared credentials appear for the provider being chosen, before it is saved.
    expect(screen.getByRole('heading', { name: 'Tencent Cloud credentials' })).toBeVisible();
    // The hidden SMTP draft is neither counted nor sent.
    expect(saveBar()).toHaveTextContent('1 unsaved change');
    expect(categoryCount('Accounts')).toBe('1');

    fireEvent.change(field('accounts.tencent_ses_from_email')!, {
      target: { value: 'noreply@example.org' },
    });
    const dialog = await openReview();
    expect(dialog).toHaveAccessibleName('Review 2 changes');
    expect(within(dialog).queryByText('SMTP host')).not.toBeInTheDocument();
    expect(within(dialog).getByText('SMTP')).toBeInTheDocument();
    expect(within(dialog).getByText('Tencent SES')).toBeInTheDocument();

    write.mockResolvedValue(
      accountProviderSnapshot(
        {
          'accounts.smtp_host': 'smtp.example.org',
          'accounts.email_provider': 'tencent_ses',
          'accounts.tencent_ses_from_email': 'noreply@example.org',
        },
        { revision: 2 },
      ),
    );
    saveIn(dialog);
    await waitFor(() => expect(dialog).not.toBeInTheDocument());
    expect(write).toHaveBeenCalledTimes(1);
    expect(write.mock.calls[0].slice(0, 2)).toEqual([
      {
        'accounts.email_provider': 'tencent_ses',
        'accounts.tencent_ses_from_email': 'noreply@example.org',
      },
      1,
    ]);
    expect(field('accounts.smtp_host')).toBeNull();
    expect(categoryCount('Accounts')).toBe(String(ALWAYS.length + 5));
  });

  it('offers the built-in mail providers by name in a labelled dropdown', async () => {
    await renderWith({});
    const provider = screen.getByRole('combobox', { name: 'Email provider' });
    expect(provider).toBe(field('accounts.email_provider'));
    expect(optionNames(provider)).toEqual(['SMTP', 'Tencent SES']);
    expect(provider).toHaveTextContent('SMTP');
    expect(openAbout('Email provider')).toHaveTextContent('DefaultSMTP');
  });

  it('keeps an unknown saved provider selectable and replaces it only when another is chosen', async () => {
    await renderWith({ 'accounts.email_provider': 'acme' });
    const provider = field('accounts.email_provider')!;
    expect(provider).toHaveTextContent('acme');
    expect(optionNames(provider)).toEqual(['SMTP', 'Tencent SES', 'acme']);

    chooseProvider('SMTP');
    expect(field('accounts.smtp_host')).toBeInTheDocument();
    chooseProvider('acme');
    expect(field('accounts.smtp_host')).toBeNull();
    expect(saveBar()).toHaveAttribute('inert');

    chooseProvider('Tencent SES');
    write.mockResolvedValue(
      accountProviderSnapshot({ 'accounts.email_provider': 'tencent_ses' }, { revision: 2 }),
    );
    await save();
    expect(write.mock.calls[0][0]).toEqual({ 'accounts.email_provider': 'tencent_ses' });
  });

  it('replaces a mistyped SMTP security saved earlier once the password is entered again', async () => {
    const snapshot = accountProviderSnapshot(
      { 'accounts.smtp_security': 'startls' },
      { secret_configured: { 'accounts.smtp_password': true } },
    );
    snapshot.definitions.find(({ key }) => key === 'accounts.smtp_password')!.sent_to = [
      'accounts.smtp_host',
      'accounts.smtp_security',
    ];
    snapshot.definitions.push({
      key: 'accounts.smtp_security',
      label: 'SMTP security',
      description: '',
      category: 'Accounts',
      kind: 'string',
      default: 'starttls',
      secret: false,
      choices: ['starttls', 'tls', 'none'],
    });
    read.mockResolvedValue(snapshot);
    render(<ApplicationSettings />);
    await screen.findByRole('heading', { name: 'Account email' });
    expect(field('accounts.smtp_security')).toHaveTextContent(/^startls$/);

    const security = screen.getByRole('combobox', { name: 'SMTP security' });
    expect(optionNames(security)).toEqual(['starttls', 'tls', 'none', 'startls']);
    chooseOption(security, 'starttls');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Review' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Enter SMTP password again, or remove it, to change SMTP security',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Replace SMTP password' }));
    fireEvent.change(field('accounts.smtp_password')!, { target: { value: 'entered-again' } });
    const dialog = await openReview();
    expect(within(dialog).getByText('startls')).toBeInTheDocument();
    expect(within(dialog).getByText('starttls')).toBeInTheDocument();
  });

  it('brings back a hidden draft when switching back, and drops all of them with Discard', async () => {
    await renderWith({ 'accounts.smtp_host': 'smtp.example.org' });
    fireEvent.change(field('accounts.smtp_host')!, { target: { value: 'draft.example.org' } });
    chooseProvider('Tencent SES');
    chooseProvider('SMTP');

    expect(field('accounts.smtp_host')).toHaveValue('draft.example.org');
    expect(field('accounts.tencent_ses_region')).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Tencent Cloud credentials' })).toBeNull();
    expect(saveBar()).toHaveTextContent('1 unsaved change');

    chooseProvider('Tencent SES');
    fireEvent.click(within(saveBar()).getByRole('button', { name: 'Discard' }));
    expect(field('accounts.smtp_host')).toHaveValue('smtp.example.org');
    expect(field('accounts.email_provider')).toHaveTextContent('SMTP');
    expect(screen.queryByRole('heading', { name: 'Tencent Cloud credentials' })).toBeNull();
    expect(write).not.toHaveBeenCalled();
  });

  it('keeps an unsent credential draft hidden while no consumer needs it', async () => {
    await renderWith({});
    chooseProvider('Tencent SES');
    fireEvent.click(screen.getByRole('button', { name: 'Add Tencent Cloud SecretId' }));
    fireEvent.change(field('accounts.tencent_secret_id')!, { target: { value: 'AKID-draft' } });

    chooseProvider('SMTP');
    expect(screen.queryByRole('heading', { name: 'Tencent Cloud credentials' })).toBeNull();
    expect(field('accounts.tencent_secret_id')).toBeNull();
    expect(saveBar()).toHaveAttribute('inert');
    const leave = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(leave);
    expect(leave.defaultPrevented).toBe(false);

    chooseProvider('Tencent SES');
    expect(field('accounts.tencent_secret_id')).toHaveValue('AKID-draft');
    expect(saveBar()).toHaveTextContent('2 unsaved changes');
    expect(write).not.toHaveBeenCalled();
  });

  it('enables phone sign-in and configures Tencent text messages in one save', async () => {
    await renderWith({ 'accounts.tencent_sms_app_id': 'stale' });
    expect(shownKeys().filter((key) => key.includes('sms'))).toEqual(['accounts.sms_enabled']);

    fireEvent.click(field('accounts.sms_enabled')!);
    expect(field('accounts.sms_provider')).toBeInTheDocument();
    expect(field('accounts.sms_code_ttl_s')).toBeInTheDocument();
    expect(field('accounts.tencent_sms_app_id')).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Tencent Cloud credentials' })).toBeNull();

    chooseOption(field('accounts.sms_provider')!, 'tencent');
    expect(field('accounts.tencent_sms_app_id')).toHaveValue('stale');
    expect(screen.getByRole('heading', { name: 'Tencent Cloud credentials' })).toBeVisible();
    fireEvent.change(field('accounts.tencent_sms_template_id')!, { target: { value: '2100' } });

    write.mockResolvedValue(
      accountProviderSnapshot(
        {
          'accounts.sms_enabled': true,
          'accounts.sms_provider': 'tencent',
          'accounts.tencent_sms_app_id': 'stale',
          'accounts.tencent_sms_template_id': '2100',
        },
        { revision: 2 },
      ),
    );
    await save();
    expect(write.mock.calls[0][0]).toEqual({
      'accounts.sms_enabled': true,
      'accounts.sms_provider': 'tencent',
      'accounts.tencent_sms_template_id': '2100',
    });
    expect(field('accounts.tencent_sms_template_id')).toHaveValue('2100');
    expect(screen.getByRole('heading', { name: 'Tencent Cloud credentials' })).toBeVisible();
  });

  it('hides phone sign-in details again when the switch is turned off', async () => {
    await renderWith({ 'accounts.sms_enabled': true, 'accounts.sms_provider': 'tencent' });
    fireEvent.change(field('accounts.tencent_sms_template_id')!, { target: { value: '2100' } });
    fireEvent.click(field('accounts.sms_enabled')!);
    expect(shownKeys().filter((key) => key.includes('sms'))).toEqual(['accounts.sms_enabled']);
    expect(screen.queryByRole('heading', { name: 'Tencent Cloud credentials' })).toBeNull();

    write.mockResolvedValue(
      accountProviderSnapshot({ 'accounts.sms_provider': 'tencent' }, { revision: 2 }),
    );
    await save();
    expect(write.mock.calls[0][0]).toEqual({ 'accounts.sms_enabled': false });
  });

  it.each<{ case: string; values: Values; link: string; opens: string }>([
    {
      case: 'an SMTP field while Tencent SES is selected',
      values: { 'accounts.email_provider': 'tencent_ses' },
      link: 'accounts.smtp_host',
      opens: 'accounts.email_provider',
    },
    {
      case: 'a Tencent text message field while phone sign-in is off',
      values: {},
      link: 'accounts.tencent_sms_template_id',
      opens: 'accounts.sms_enabled',
    },
    {
      case: 'a Tencent text message field while another provider is selected',
      values: { 'accounts.sms_enabled': true },
      link: 'accounts.tencent_sms_app_id',
      opens: 'accounts.sms_provider',
    },
  ])('opens the governing setting for a link to $case', async ({ values, link, opens }) => {
    window.history.replaceState(null, '', `#application-setting-${encodeURIComponent(link)}`);
    await renderWith(values);
    await waitFor(() => expect(field(opens)).toHaveFocus());
    expect(field(link)).toBeNull();
  });
});
