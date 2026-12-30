// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// People, for an application waiting for review: how long it has waited, and
// the other accounts that already have the name it gave; for any account, a
// mark when another listed account has its name, and who reviewed it. All
// follow the administrator's language.

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as api from '@/lib/api/accounts';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';

import AccountsPage from './page';
import { AccountHistory } from './AccountHistory';
import { timeWaited } from './accountStates';
import { SameNameNotice } from './SameNameNotice';
import { defaultRunningTurns } from '@/test/accounts';

const auth = vi.hoisted(() => ({ state: { user: { id: 'admin' } }, refreshUser: vi.fn() }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => auth.state.user.id,
}));
vi.mock('@/lib/api/accounts', () => ({ listAccounts: vi.fn(), updateAccount: vi.fn() }));
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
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
    running_turns: defaultRunningTurns,
    ...overrides,
  } satisfies AccountEntry;
}

/** The Access cell of the row whose account signs in with `label`. */
function access(label: string): HTMLElement {
  const row = screen.getByText(label).closest('tr')!;
  return within(row).getAllByRole('cell')[0];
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
  it('counts whole hours, then whole days, from when it was sent or the account was made', () => {
    const now = Date.parse(NOW);
    const t: Translator = (key, vars) => translate('en', key, vars);
    const waited = (sent: string) => timeWaited(applicant('a', sent), t, now);
    expect(waited('2026-12-10T12:00:00Z')).toBe('5 days');
    expect(waited('2026-12-14T11:00:00Z')).toBe('1 day');
    expect(waited('2026-12-14T13:00:00Z')).toBe('23 hours');
    expect(waited('2026-12-15T10:30:00Z')).toBe('1 hour');
    expect(waited('2026-12-15T11:30:00Z')).toBe('Under 1 hour');
    const unsent = applicant('a', '');
    expect(
      timeWaited({ ...unsent, waitlist: { ...unsent.waitlist, submitted_at: null } }, t, now),
    ).toBe('14 days');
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

    await screen.findByText('week@example.test');
    expect(access('week@example.test')).toHaveTextContent(/^Waiting7 days$/);
    expect(within(access('week@example.test')).getByText('7 days')).toHaveAttribute(
      'title',
      'Waiting since 8 Dec 2026',
    );
    expect(access('day@example.test')).toHaveTextContent(/^Waiting1 day$/);
    expect(access('new@example.test')).toHaveTextContent(/^Waiting3 hours$/);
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

    await screen.findAllByText('7 天');
    expect(within(access('week@example.test')).getByText('7 天')).toHaveAttribute(
      'title',
      '自 2026年12月8日 起等待',
    );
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

  it('names the other account beside the application, and links to it', () => {
    render(<SameNameNotice account={grace} />);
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
    const shared: AccountEntry = {
      ...grace,
      same_name: {
        total: 5,
        accounts: [
          { id: 'lead-id', label: 'lead@example.test', is_admin: true },
          { id: 'b', label: 'grace-ops', is_admin: false },
          { id: 'c', label: 'c@example.test', is_admin: false },
        ],
      },
    };
    render(
      <LocaleProvider>
        <LanguageMenu />
        <SameNameNotice account={shared} />
      </LocaleProvider>,
    );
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

  it('says nothing for an application no other account shares a name with', () => {
    const { container } = render(<SameNameNotice account={{ ...grace, same_name: null }} />);
    expect(container).toBeEmptyDOMElement();
  });
});

/** An account People lists, with the name it chose. */
function named(id: string, name: string, overrides: Partial<AccountEntry> = {}): AccountEntry {
  const email = `${id}@example.test`;
  return applicant(id, '2026-12-14T12:00:00Z', {
    waitlist: {
      status: 'approved',
      purpose: 'Research project',
      review_reason: null,
      version: 2,
      submitted_at: '2026-12-10T12:00:00Z',
      reviewed_at: '2026-12-11T12:00:00Z',
    },
    identity: {
      locale: null,
      email,
      email_verified: true,
      login_name: null,
      phone: null,
      has_password: true,
      identity_verified: true,
      user_name: name,
      label: email,
    },
    ...overrides,
  });
}

describe('accounts with one name, and who reviewed them', () => {
  it('marks two listed accounts that share a name as every admin page does, and names the other in the card', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [named('ada', 'Ada Example'), named('ada2', ' ada  example'), named('bo', 'Bo')],
      total: 3,
    });
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AccountsPage />
      </LocaleProvider>,
    );
    await screen.findByText('ada@example.test');
    expect(screen.getAllByRole('img', { name: 'Same name as another account' })).toHaveLength(2);

    // Walking the rows focuses their names, which opens nothing over them. The initial opens the
    // card every admin page shows, with the full ID to copy, and Tab stops there.
    const opened = vi.fn((event: MouseEvent) => event.preventDefault());
    screen.getByRole('link', { name: 'Ada Example' }).addEventListener('click', opened);
    fireEvent.focus(screen.getByRole('link', { name: 'Ada Example' }));
    expect(screen.queryByRole('group', { name: 'About Ada Example' })).toBeNull();
    const initial = screen.getByRole('button', { name: 'About Ada Example' });
    expect(initial.tabIndex).toBe(0);
    fireEvent.click(initial);
    const card = screen.getByRole('group', { name: 'About Ada Example' });
    expect(within(card).getByRole('link', { name: 'ada2@example.test' })).toHaveAttribute(
      'href',
      '/admin/users/ada2',
    );
    expect(within(card).getByRole('button', { name: 'Copy the account ID' })).toBeInTheDocument();
    // A click in the card is the card's, not the row's.
    fireEvent.click(card);
    expect(opened).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(await screen.findAllByRole('img', { name: '与另一个账号同名' })).toHaveLength(2);
  });

  it('names the administrator who reviewed an account, in the administrator’s language', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [named('01ADMIN', 'Ada Admin')] });
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AccountHistory account={named('bo', 'Bo', { reviewed_by: 'admin:01ADMIN' })} />
      </LocaleProvider>,
    );

    // Not `admin:<id>`: the administrator's name and email, linking to its page.
    const reviewer = await screen.findByRole('link', { name: 'Ada Admin 01ADMIN@example.test' });
    expect(reviewer).toHaveAttribute('href', '/admin/users/01ADMIN');
    expect(screen.queryByText(/admin:01ADMIN/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    fireEvent.focus(await screen.findByRole('link', { name: 'Ada Admin 01ADMIN@example.test' }));
    const card = screen.getByRole('group', { name: 'Ada Admin 的账号信息' });
    expect(card.closest('[lang]')).toHaveAttribute('lang', 'zh-Hans');
    expect(within(card).getByRole('button', { name: '复制账号 ID' })).toBeInTheDocument();
  });
});
