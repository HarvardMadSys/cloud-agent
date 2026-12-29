// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listAdminAuditLog } from '@/lib/api/admin';
import { getSecurityChecks, type AdminSecurityChecks } from '@/lib/api/adminOverview';
import { listAccounts, listListedAdministrators, type AccountEntry } from '@/lib/api/accounts';
import { listAdminTokens } from '@/lib/api/adminTokens';
import { ABOVE_WAIT_MS } from '@/components/ui/BelowRead';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';

import { CHECK_TITLES } from '../overview/security';
import AdminSecurityPage from './page';

vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock('@/lib/api/admin', () => ({ listAdminAuditLog: vi.fn() }));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
  })),
}));
vi.mock('@/lib/api/adminOverview', () => ({
  getSecurityChecks: vi.fn(),
  getAdminOverview: vi.fn(),
  getAdminOverviewTopUsers: vi.fn(),
}));
vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(),
  listListedAdministrators: vi.fn(),
}));
vi.mock('@/lib/api/adminTokens', () => ({
  listAdminTokens: vi.fn(),
  createAdminToken: vi.fn(),
  revokeAdminToken: vi.fn(),
}));

const CHECKS: AdminSecurityChecks = {
  generated_at: '2026-12-20T12:00:00Z',
  checks: [
    { id: 'alert_webhook', status: 'warning', configured: false, setting: 'alerts.webhook_url' },
    { id: 'status_page', status: 'passed', configured: true, setting: 'site.status_url' },
  ],
};

function person(id: string, name: string | null, over: Partial<AccountEntry> = {}): AccountEntry {
  const email = `${id}@example.edu`;
  return {
    id,
    email,
    email_verified: true,
    status: 'active',
    is_admin: true,
    admin_by_setting: false,
    waitlist: {
      status: 'approved',
      purpose: '',
      review_reason: null,
      version: 1,
      submitted_at: null,
      reviewed_at: null,
    },
    created_at: '2026-01-01T00:00:00Z',
    identity: {
      email,
      email_verified: true,
      has_password: true,
      identity_verified: true,
      label: email,
      user_name: name,
    },
    running_turns: { mode: 'default', limit: null, default_limit: null },
    ...over,
  };
}

function page(accounts: AccountEntry[], total = accounts.length) {
  return { accounts, total, counts: {} };
}

function listed(waiting: AccountEntry[], without = 0) {
  return { accounts: waiting, without_account: without };
}

function granted(...entries: { target_id: string; created_at: string; success?: boolean }[]) {
  return {
    entries: entries.map((entry) => ({ success: true, ...entry })),
    next_before: null,
  } as unknown as Awaited<ReturnType<typeof listAdminAuditLog>>;
}

const accounts = vi.mocked(listAccounts);
const setting = vi.mocked(listListedAdministrators);
const audit = vi.mocked(listAdminAuditLog);
const people = async () =>
  within(await screen.findByRole('list', { name: 'Administrators' })).getAllByRole('listitem');

beforeEach(() => {
  vi.mocked(getSecurityChecks).mockReset().mockResolvedValue(CHECKS);
  vi.mocked(listAdminTokens)
    .mockReset()
    .mockResolvedValue({ tokens: [], default_expiry_days: 90, max_expiry_days: 365 });
  accounts.mockReset().mockResolvedValue(page([person('ada', 'Ada Marsh')]));
  setting.mockReset().mockResolvedValue(listed([]));
  audit.mockReset().mockResolvedValue(granted());
});
afterEach(cleanup);

describe('Admin → Security', () => {
  it('shows each check with its state and where it is changed', async () => {
    render(<AdminSecurityPage />);
    const checks = await screen.findByRole('list', { name: 'Security checks' });
    const [webhook, status] = within(checks).getAllByRole('listitem');
    expect(webhook).toHaveTextContent('Warning');
    expect(webhook).toHaveTextContent('Alert webhook');
    expect(webhook).toHaveTextContent('Queue and server alerts reach only');
    expect(within(webhook).getByRole('link', { name: 'Alert webhook setting' })).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-alerts.webhook_url',
    );
    expect(within(webhook).getByRole('link')).toHaveTextContent('Setting');
    expect(status).toHaveTextContent('Passed');
    expect(screen.getByText('1 of 2 passed')).toBeInTheDocument();
  });

  it('names each place where a check that fails for two reasons is changed', async () => {
    vi.mocked(getSecurityChecks).mockResolvedValue({
      ...CHECKS,
      checks: [
        {
          id: 'signup',
          status: 'failed',
          signup_open: true,
          approval: 'domains',
          signup_domains: 0,
          provider_approves: true,
        },
      ],
    });
    render(<AdminSecurityPage />);
    const checks = await screen.findByRole('list', { name: 'Security checks' });
    expect(
      within(checks)
        .getAllByRole('link')
        .map((link) => link.textContent),
    ).toEqual(['Approval settings', 'Provider approval setting']);
  });

  it('names every administrator, and since when each is one', async () => {
    accounts.mockResolvedValue(
      page([
        person('ben', 'Ben Holt'),
        person('cleo', null),
        person('ada', 'Ada Marsh', { admin_by_setting: true }),
        person('dan', 'Dan Reed', { status: 'suspended' }),
        person('gone', 'Gone Now', { status: 'deleted' }),
      ]),
    );
    audit.mockImplementation(async (query) => {
      if (query?.action !== 'agent.local_account.grant_admin') {
        return granted({ target_id: 'dan', created_at: '2025-01-05T12:00:00Z' });
      }
      return granted(
        { target_id: 'cleo', created_at: '2025-11-20T12:00:00Z', success: false },
        { target_id: 'cleo', created_at: '2025-11-09T12:00:00Z' },
        { target_id: 'cleo', created_at: '2025-02-01T12:00:00Z' },
      );
    });
    render(<AdminSecurityPage />);

    const rows = await people();
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^Ada Marsh.*Always an administrator$/),
      expect.stringMatching(/^Ben Holt.*Date not recorded$/),
      expect.stringMatching(/^cleo@example\.edu.*Granted 9 Nov 2025$/),
      expect.stringMatching(/^Dan ReedSuspended.*Granted 5 Jan 2025$/),
    ]);
    expect(within(rows[1]).getByRole('link', { name: 'Ben Holt' })).toHaveAttribute(
      'href',
      '/admin/users/ben',
    );
    expect(accounts).toHaveBeenCalledWith('', 0, expect.anything(), { admin: true });
  });

  it('reads on until it has every administrator', async () => {
    accounts
      .mockResolvedValueOnce(page([person('ada', 'Ada Marsh')], 2))
      .mockResolvedValueOnce(page([person('ben', 'Ben Holt')], 2));
    render(<AdminSecurityPage />);
    expect(await people()).toHaveLength(2);
    expect(accounts).toHaveBeenLastCalledWith('', 1, expect.anything(), { admin: true });
  });

  const member = { is_admin: false, admin_by_setting: undefined };
  const noList = /listed here once the update of the control plane is finished/;
  it.each([
    ['only others', [person('eve', 'Eve Lane', member)]],
    [
      'some of them',
      [person('ada', 'Ada Marsh', { admin_by_setting: undefined }), person('eve', 'Eve', member)],
    ],
    ['only administrators', [person('ada', 'Ada Marsh', { admin_by_setting: undefined })]],
  ])(
    'lists nobody while the control plane is the one before, which answers with %s',
    async (_, first) => {
      accounts.mockResolvedValueOnce(page(first, 900));
      render(<AdminSecurityPage />);
      expect(await screen.findByText(noList)).toBeInTheDocument();
      expect(screen.queryByRole('list', { name: 'Administrators' })).toBeNull();
      expect(screen.queryByText('No account is an administrator.')).toBeNull();
      expect(accounts).toHaveBeenCalledTimes(1);

      fireEvent.click(screen.getByRole('button', { name: 'Retry the administrators' }));
      expect(await people()).toHaveLength(1);
      expect(screen.queryByText(noList)).toBeNull();
    },
  );

  it('lists nobody when the control plane does not know who else the setting names', async () => {
    accounts.mockResolvedValue(page([]));
    setting.mockRejectedValue(new APIError('not_found', 'Account not found', 404));
    render(<AdminSecurityPage />);
    expect(await screen.findByText(noList)).toBeInTheDocument();
    expect(screen.queryByText('No account is an administrator.')).toBeNull();
  });

  it('names those whom the setting makes administrators later, and counts the rest', async () => {
    const later = { is_admin: false, admin_by_setting: true };
    setting.mockResolvedValue(
      listed(
        [
          person('ben', 'Ben Holt', later),
          person('cleo', 'Cleo Fox', { is_admin: false }),
          person('dan', 'Dan Reed', { ...later, status: 'suspended' }),
          person('eve', 'Eve Lane', { ...later, status: 'deleted' }),
        ],
        2,
      ),
    );
    render(<AdminSecurityPage />);
    expect((await people()).map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^Ada Marsh/),
      expect.stringMatching(/^Ben Holt.*Administrator at the next sign-in$/),
      expect.stringMatching(/^Cleo Fox.*Administrator once its email is confirmed$/),
      expect.stringMatching(/^Dan ReedSuspended.*Not an administrator while suspended$/),
      expect.stringMatching(/^Eve LaneClosed.*Not an administrator while closed$/),
    ]);
    const rest = screen.getByText(/have no account yet/);
    expect(rest).toHaveTextContent('2 addresses in the setting have no account yet.');
    expect(within(rest).getByRole('link', { name: 'the setting' })).toHaveAttribute(
      'href',
      '/admin/settings#application-setting-accounts.admin_emails',
    );
  });

  it('says before which day a grant was that is older than the records it read', async () => {
    accounts.mockResolvedValue(page([person('ada', 'Ada Marsh'), person('ben', 'Ben Holt')]));
    audit.mockImplementation(async ({ action } = {}) =>
      action === 'agent.local_account.grant_admin'
        ? {
            ...granted(
              { target_id: 'ada', created_at: '2025-11-09T12:00:00Z' },
              { target_id: 'gone', created_at: '2025-02-01T12:00:00Z' },
            ),
            next_before: 7,
          }
        : granted(),
    );
    render(<AdminSecurityPage />);
    const [ada, ben] = await people();
    expect(ada).toHaveTextContent(/Granted 9 Nov 2025$/);
    expect(ben).toHaveTextContent(/Granted before 1 Feb 2025$/);
  });

  it('says why the dates could not be read, and reads them again', async () => {
    audit.mockRejectedValueOnce(new APIError('unavailable', 'Service unavailable', 503));
    render(<AdminSecurityPage />);
    expect((await people())[0]).toHaveTextContent('Date not read');
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The dates could not be read: Service unavailable',
    );
    audit.mockResolvedValue(granted({ target_id: 'ada', created_at: '2025-11-09T12:00:00Z' }));
    fireEvent.click(screen.getByRole('button', { name: 'Retry the dates' }));
    await waitFor(async () => expect((await people())[0]).toHaveTextContent('Granted 9 Nov 2025'));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says what is still being read once it no longer waits for it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const never = () => new Promise<never>(() => undefined);
      vi.mocked(getSecurityChecks).mockImplementation(never);
      audit.mockImplementation(never);
      const people = deferred<ReturnType<typeof page>>();
      accounts.mockReturnValue(people.promise);
      render(<AdminSecurityPage />);
      await vi.advanceTimersByTimeAsync(ABOVE_WAIT_MS);
      expect(screen.getByText('Reading the checks…')).toBeInTheDocument();
      for (const title of Object.values(CHECK_TITLES))
        expect(screen.getByText(title)).toBeInTheDocument();
      expect(screen.getByText('Reading the administrators…')).toBeInTheDocument();
      people.resolve(page([person('ada', 'Ada Marsh')]));
      expect(await screen.findByText('Reading the date…')).toBeInTheDocument();
      expect(screen.queryByText('Reading the administrators…')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows the other sections when one cannot be read, and reads that one again', async () => {
    vi.mocked(getSecurityChecks).mockRejectedValueOnce(
      new APIError('unavailable', 'Service unavailable', 503),
    );
    render(<AdminSecurityPage />);
    expect(await people()).toHaveLength(1);
    expect(screen.getByRole('alert')).toHaveTextContent('Service unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Retry the checks' }));
    expect(await screen.findByRole('list', { name: 'Security checks' })).toBeInTheDocument();
  });

  it('says so when the session may not administer the deployment', async () => {
    accounts.mockRejectedValue(new APIError('forbidden', 'Not an administrator', 403));
    render(<AdminSecurityPage />);
    await waitFor(() =>
      expect(screen.getByText('Security is visible to admins only.')).toBeInTheDocument(),
    );
  });
});
