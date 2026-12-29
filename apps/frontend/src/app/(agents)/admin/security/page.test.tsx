// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { listAdminAuditLog } from '@/lib/api/admin';
import { getSecurityChecks, type AdminSecurityChecks } from '@/lib/api/adminOverview';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';
import { listAdminTokens } from '@/lib/api/adminTokens';
import { APIError } from '@/lib/utils/errors';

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

function granted(...entries: { target_id: string; created_at: string; success?: boolean }[]) {
  return {
    entries: entries.map((entry) => ({ success: true, ...entry })),
    next_before: null,
  } as unknown as Awaited<ReturnType<typeof listAdminAuditLog>>;
}

const accounts = vi.mocked(listAccounts);
const audit = vi.mocked(listAdminAuditLog);
const people = async () =>
  within(await screen.findByRole('list', { name: 'Administrators' })).getAllByRole('listitem');

beforeEach(() => {
  vi.mocked(getSecurityChecks).mockReset().mockResolvedValue(CHECKS);
  vi.mocked(listAdminTokens)
    .mockReset()
    .mockResolvedValue({ tokens: [], default_expiry_days: 90, max_expiry_days: 365 });
  accounts.mockReset().mockResolvedValue(page([person('ada', 'Ada Marsh')]));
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

  it('leaves out everyone else that a server without the filter answers with', async () => {
    accounts.mockResolvedValue(
      page([person('ada', 'Ada Marsh'), person('eve', 'Eve Lane', { is_admin: false })], 900),
    );
    render(<AdminSecurityPage />);
    expect(await people()).toHaveLength(1);
    expect(accounts).toHaveBeenCalledTimes(1);
  });

  it('names the administrators when the audit log cannot be read', async () => {
    audit.mockRejectedValue(new APIError('unavailable', 'Service unavailable', 503));
    render(<AdminSecurityPage />);
    expect((await people())[0]).toHaveTextContent('Date not read');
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
