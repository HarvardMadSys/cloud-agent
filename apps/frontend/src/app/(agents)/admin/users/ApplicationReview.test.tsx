// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// People, for an application waiting for review: how long it has waited, and
// the other accounts that already have the name it gave. Both follow the
// administrator's language.

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as api from '@/lib/api/accounts';
import type { AccountEntry } from '@/lib/api/accounts';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import AccountsPage from './page';
import { daysWaiting } from './UserTable';

const auth = vi.hoisted(() => ({ state: { user: { id: 'admin' } }, refreshUser: vi.fn() }));
vi.mock('@/components/providers/AuthProvider', () => ({ useAuth: () => auth }));
vi.mock('@/lib/api/accounts', () => ({ listAccounts: vi.fn(), updateAccount: vi.fn() }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));

// Noon UTC is the same calendar day in every time zone the tests may run in.
const NOW = '2026-12-15T12:00:00Z';

function applicant(id: string, submitted: string, overrides: Partial<AccountEntry> = {}) {
  return {
    id,
    email: `${id}@example.test`,
    email_verified: false,
    status: 'active',
    is_admin: false,
    waitlist: {
      status: 'pending',
      purpose: 'Research project',
      review_reason: null,
      version: 1,
      submitted_at: submitted,
      reviewed_at: null,
    },
    created_at: '2026-12-01T12:00:00Z',
    ...overrides,
  } satisfies AccountEntry;
}

/** The Access cell of the row whose account signs in with `label`. */
function access(label: string): HTMLElement {
  const row = screen.getByRole('button', { name: `Details for ${label}` }).closest('tr')!;
  return within(row).getAllByRole('cell')[1];
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/admin/users');
  window.localStorage.clear();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(NOW));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('how long an application has waited', () => {
  it('counts whole days from when it was sent, or from when the account was made', () => {
    const now = Date.parse(NOW);
    expect(daysWaiting(applicant('a', '2026-12-10T12:00:00Z'), now)).toBe(5);
    expect(daysWaiting(applicant('a', '2026-12-14T11:00:00Z'), now)).toBe(1);
    expect(daysWaiting(applicant('a', '2026-12-14T13:00:00Z'), now)).toBe(0);
    const unsent = applicant('a', '');
    expect(
      daysWaiting({ ...unsent, waitlist: { ...unsent.waitlist, submitted_at: null } }, now),
    ).toBe(14);
  });

  it('says it beside each application waiting, with the day it was sent on hover', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [
        applicant('week', '2026-12-08T12:00:00Z'),
        applicant('day', '2026-12-14T09:00:00Z'),
        applicant('new', '2026-12-15T09:00:00Z'),
        applicant('member', '2026-12-01T12:00:00Z', {
          waitlist: { ...applicant('x', '').waitlist, status: 'approved' },
        }),
      ],
      total: 4,
    });
    render(<AccountsPage />);

    await screen.findByRole('button', { name: 'Details for week@example.test' });
    expect(access('week@example.test')).toHaveTextContent(/^Waiting for review7 daysReview$/);
    expect(within(access('week@example.test')).getByText('7 days')).toHaveAttribute(
      'title',
      'Waiting since 12/8/2026',
    );
    expect(access('day@example.test')).toHaveTextContent(/^Waiting for review1 dayReview$/);
    expect(access('new@example.test')).toHaveTextContent(/^Waiting for review< 1 dayReview$/);
    // An application decided has nothing to wait for.
    expect(access('member@example.test')).toHaveTextContent(/^Approved$/);
  });

  it("says it in the administrator's language", async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [applicant('week', '2026-12-08T12:00:00Z')],
      total: 1,
    });
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AccountsPage />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    const badge = await screen.findByText('7 天');
    expect(badge).toHaveAttribute('title', '自 2026/12/8 起等待');
  });
});

describe('an application with a name another account has', () => {
  const grace = applicant('grace', '2026-12-14T12:00:00Z', {
    identity: {
      locale: null,
      email: 'grace@example.test',
      email_verified: false,
      login_name: null,
      phone: null,
      has_password: true,
      identity_verified: false,
      user_name: 'Grace Hopper',
      label: 'grace@example.test',
    },
    same_name: {
      total: 1,
      accounts: [{ id: 'lead-id', label: 'lead@example.test', is_admin: true }],
    },
  });

  it('names the other account beside the application, and links to it', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [grace], total: 1 });
    render(<AccountsPage />);

    // Nothing in the row: the review says it.
    await screen.findByRole('button', { name: 'Review grace@example.test' });
    expect(screen.queryByText(/already has the name/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Review grace@example.test' }));

    const notice = screen.getByText(
      'Another account already has the name “Grace Hopper”:',
    ).parentElement!;
    const other = within(notice).getByRole('link', { name: 'lead@example.test' });
    expect(other).toHaveAttribute('href', '/admin/users/lead-id');
    expect(other.parentElement).toHaveTextContent(/^lead@example\.testAdmin$/);
    // Every account with the name is listed, so there is nothing to search for.
    expect(within(notice).queryByRole('link', { name: /^Search People/ })).toBeNull();
  });

  it('counts the ones it does not list and searches People for them', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [
        {
          ...grace,
          same_name: {
            total: 5,
            accounts: [
              { id: 'lead-id', label: 'lead@example.test', is_admin: true },
              { id: 'b', label: 'grace-ops', is_admin: false },
              { id: 'c', label: 'c@example.test', is_admin: false },
            ],
          },
        },
      ],
      total: 1,
    });
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AccountsPage />
      </LocaleProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Review grace@example.test' }));

    const notice = screen.getByText(
      '5 other accounts already have the name “Grace Hopper”:',
    ).parentElement!;
    expect(within(notice).getAllByRole('listitem')).toHaveLength(3);
    expect(
      within(notice).getByRole('link', { name: 'Search People for “Grace Hopper”' }),
    ).toHaveAttribute('href', '/admin/users?q=Grace+Hopper');

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(await screen.findByText('另有 5 个账号也叫“Grace Hopper”：')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '在人员中搜索“Grace Hopper”' })).toBeInTheDocument();
  });

  it('says nothing for an application no other account shares a name with', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [{ ...grace, same_name: null }],
      total: 1,
    });
    render(<AccountsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review grace@example.test' }));
    expect(screen.getByText('Research project')).toBeInTheDocument();
    expect(screen.queryByText(/already ha(s|ve) the name/)).toBeNull();
  });
});
