// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as accounts from '@/lib/api/accounts';
import type { AccountEntry } from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { LanguageMenu } from '@/test/locale';
import * as usage from '@/lib/api/adminUsage';
import { openReview } from '@/components/features/admin/values/editingTestHelpers';
import { deferred } from '@/test/deferred';
import { openAbout } from '../../aboutTestFixtures';
import { selectionFromQuery } from '../../activity/filters';
import { ask, offered } from '../accessTestFixtures';
import { onDomainList } from '../AccountFacts';
import { ANSWER_MS } from '../answer';
import UserPage from './page';
import { defaultRunningTurns } from '@/test/accounts';

const auth = vi.hoisted(() => ({
  state: { user: { id: 'admin' } },
  refreshUser: vi.fn(),
}));
const router = vi.hoisted(() => ({ push: vi.fn() }));
// The page's own address: whose it is, and in `from` the People view it was opened from.
const address = vi.hoisted(() => ({ id: '', query: '' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => auth.state.user.id,
}));
vi.mock('@/lib/api/accounts', () => ({ listAccounts: vi.fn(), updateAccount: vi.fn() }));
vi.mock('@/lib/api/adminUsage', () => ({ getAdminUsage: vi.fn() }));
vi.mock('@/lib/api/accountAdmin', () => ({
  getAccount: vi.fn(),
  listAccountCredentials: vi.fn(),
  listLoginEvents: vi.fn(),
  listOwnedTeams: vi.fn(),
  listSignupDomains: vi.fn(),
  getAccountImpact: vi.fn(),
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({ accountId: address.id }),
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(address.query),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));

const NOON = '2026-12-19T12:00:00Z';
// Access withdrawn from an account that is still active, the one People's
// views missed before Withdrawn.
const withdrawn: AccountEntry = {
  id: '01WITHDRAWN',
  email: 'former@example.test',
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: {
    status: 'revoked',
    purpose: 'Thesis experiments',
    review_reason: 'Project ended',
    version: 7,
    submitted_at: '2026-10-01T12:00:00Z',
    reviewed_at: '2026-12-01T12:00:00Z',
  },
  created_at: '2026-10-01T12:00:00Z',
  running_turns: defaultRunningTurns,
  last_login_at: '2026-12-11T12:00:00Z',
  last_active_at: NOON,
  identity: {
    locale: null,
    email: 'former@example.test',
    email_verified: true,
    login_name: null,
    phone: null,
    has_password: true,
    identity_verified: true,
    user_name: 'Former Member',
    label: 'former@example.test',
  },
  teams: [{ id: 'team-lab', name: 'Lab', role: 'member' }],
};

/** Usage of so many turns and tokens; the page reads nothing else of it. */
const used = (run_count: number, tokens: number | null) =>
  ({
    summary: { run_count, totals: { tokens_in: tokens, tokens_out: tokens && 0 } },
  }) as unknown as usage.AdminUsage;

const listed = (...domains: string[]) =>
  ({
    approval_policy: 'domains',
    domains: domains.map((domain) => ({ domain, is_wildcard: false })),
  }) as admin.SignupDomains;

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  address.id = '01WITHDRAWN';
  address.query = '';
  window.localStorage.clear();
  vi.mocked(admin.getAccount).mockResolvedValue(withdrawn);
  vi.mocked(admin.listAccountCredentials).mockResolvedValue({
    credentials: [
      {
        kind: 'github',
        id: '42',
        name: 'former-gh',
        provider: null,
        identifier: null,
        enabled: true,
        added_at: '2026-10-02T12:00:00Z',
        last_used_at: null,
      },
    ],
  });
  vi.mocked(usage.getAdminUsage).mockResolvedValue(used(0, null));
  vi.mocked(admin.listSignupDomains).mockResolvedValue(listed());
  auth.state.user.id = 'admin';
  auth.refreshUser.mockResolvedValue(undefined);
});
afterEach(() => cleanup());

/** The page of `id`, as opened from the People view of `from`. */
function open(id = '01WITHDRAWN', from?: string) {
  address.id = id;
  address.query = from === undefined ? '' : `from=${encodeURIComponent(from)}`;
  return render(<UserPage />);
}
const heading = (name: string | RegExp) => screen.findByRole('heading', { level: 1, name });
/** The value beside `label` in the section called `section`. */
const fact = (section: string, label: string) =>
  within(screen.getByRole('region', { name: section }))
    .getByText(label)
    .closest('dt')!.nextElementSibling as HTMLElement;

describe('the page of one user', () => {
  it('has every figure its row in People has, and what the account is about', async () => {
    vi.mocked(usage.getAdminUsage).mockResolvedValue(used(1234, 5_600_000));
    open();
    await heading('Former Member');
    expect(admin.getAccount).toHaveBeenCalledWith('01WITHDRAWN', expect.any(AbortSignal));
    expect(screen.getByRole('link', { name: 'Users' })).toHaveAttribute('href', '/admin/users');
    // Under the name: whether it has access, and how it signs in. That it is active goes unsaid.
    const head = screen.getByRole('banner');
    expect(within(head).getByText('Access withdrawn')).toBeInTheDocument();
    expect(within(head).getByText('former@example.test')).toBeInTheDocument();
    expect(within(head).queryByText('Admin')).toBeNull();

    expect(fact('Account', 'Email')).toHaveTextContent('former@example.test');
    expect(fact('Account', 'Verification')).toHaveTextContent('Identity verified');
    expect(within(fact('Account', 'Teams')).getByRole('link', { name: 'Lab' })).toHaveAttribute(
      'href',
      '/admin/users/teams/team-lab',
    );
    const time = (label: string) => fact('Account', label).querySelector('time');
    expect(time('Joined')).toHaveAttribute('dateTime', '2026-10-01T12:00:00Z');
    expect(time('Last sign-in')).toHaveAttribute('dateTime', '2026-12-11T12:00:00Z');
    expect(time('Last active')).toHaveAttribute('dateTime', NOON);
    expect(openAbout('Last active')).toHaveTextContent(
      /^When this account last signed in, .*started a run/,
    );
    expect(fact('Account', 'Account ID')).toHaveTextContent('01WITHDRAWN');
    expect(screen.getByRole('button', { name: 'Copy the account ID' })).toBeInTheDocument();

    // Its application is decided, so it is history, with what was written and why.
    expect(screen.queryByRole('region', { name: 'Application' })).toBeNull();
    const history = screen.getByRole('region', { name: 'History' });
    const rows = within(history).getAllByRole('listitem');
    expect(rows[0]).toHaveTextContent('Access withdrawn');
    expect(rows[0]).toHaveTextContent('Project ended');
    expect(rows[1]).toHaveTextContent('Applied');
    expect(rows[1]).toHaveTextContent('Thesis experiments');
    expect(within(history).getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?user=01WITHDRAWN',
    );
    expect(within(history).getByRole('button', { name: 'Show sign-in history' })).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Note for administrators' })).toBeVisible();

    // What it connected and what it used, read for this account.
    const connected = screen.getByRole('region', { name: 'Connected credentials' });
    expect(await within(connected).findAllByText('former-gh')).not.toHaveLength(0);
    expect(admin.listAccountCredentials).toHaveBeenCalledWith(
      '01WITHDRAWN',
      expect.any(AbortSignal),
    );
    expect(await screen.findByText('1,234')).toBeInTheDocument();
    expect(fact('Usage, last 7 days', 'Turns')).toHaveTextContent('1,234');
    expect(fact('Usage, last 7 days', 'Tokens')).toHaveTextContent('5.6M');
    const [filters] = vi.mocked(usage.getAdminUsage).mock.calls[0];
    expect(filters.user_id).toBe('01WITHDRAWN');
    expect(Date.parse(filters.until!) - Date.parse(filters.since!)).toBe(7 * 86_400_000);
    const activity = screen.getByRole<HTMLAnchorElement>('link', { name: 'Activity' });
    expect(activity).toHaveAttribute('href', '/admin/activity?days=7&user_id=01WITHDRAWN');
    // Activity refuses a filter without its period.
    const opened = selectionFromQuery(new URL(activity.href).search);
    expect([opened.error, opened.days, opened.filters.user_id]).toEqual([null, 7, '01WITHDRAWN']);
  });

  it('saves its limit and notes with a note for the Audit log', async () => {
    open();
    fireEvent.change(await screen.findByRole('textbox', { name: 'Running turns' }), {
      target: { value: '5' },
    });
    const review = await openReview();
    expect(within(review).getByRole('textbox', { name: 'Note (optional)' })).toBeVisible();
  });

  it('has nothing that is read later over a field', async () => {
    vi.mocked(admin.getAccount).mockResolvedValue({ ...withdrawn, status: 'deleted' });
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({
      teams: [{ id: 'lab', name: 'Lab', members: [], ineligible_members: 0, revision: 1 }],
    });
    open();
    const teams = await screen.findByRole('region', { name: /^Teams/ });
    const last = screen.getByRole('textbox', { name: 'Suspension message' });
    for (const late of [
      teams,
      screen.getByRole('region', { name: 'Usage, last 7 days' }),
      screen.getByRole('region', { name: 'Connected credentials' }),
    ])
      expect(last.compareDocumentPosition(late)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it('says that usage could not be read, and has the rest of the page', async () => {
    vi.mocked(usage.getAdminUsage).mockRejectedValue(new Error('Usage is unavailable'));
    open();
    expect(await screen.findByText(/Usage is unavailable/)).toBeInTheDocument();
    expect(fact('Usage, last 7 days', 'Turns')).toHaveTextContent('—');
    expect(fact('Account', 'Email')).toHaveTextContent('former@example.test');
  });

  it('says that the account is suspended before anything else, and that it is an administrator', async () => {
    vi.mocked(admin.getAccount).mockResolvedValue({
      ...withdrawn,
      status: 'suspended',
      is_admin: true,
      waitlist: { ...withdrawn.waitlist, status: 'approved' },
    });
    open();
    await heading('Former Member Admin');
    const head = screen.getByRole('banner');
    expect(within(head).getByText('Admin')).toBeInTheDocument();
    const suspended = within(head).getByText('Suspended');
    const approved = within(head).getByText('Approved');
    expect(
      suspended.compareDocumentPosition(approved) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('says of a suspended account only that, where its access went with it', async () => {
    vi.mocked(admin.getAccount).mockResolvedValue({ ...withdrawn, status: 'suspended' });
    open();
    await heading('Former Member');
    const head = screen.getByRole('banner');
    expect(within(head).getByText('Suspended')).toBeInTheDocument();
    expect(within(head).queryByText('Access withdrawn')).toBeNull();
  });

  it('reads the account again after an action, and stays on it', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(withdrawn);
    open();
    await heading('Former Member');
    const dialog = ask('Approve access');
    vi.mocked(admin.getAccount).mockResolvedValue({
      ...withdrawn,
      waitlist: { ...withdrawn.waitlist, status: 'approved', version: 8 },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve access' }));
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledWith(
        withdrawn,
        'approve',
        '',
        expect.any(AbortSignal),
      ),
    );
    expect(await within(screen.getByRole('banner')).findByText('Approved')).toBeInTheDocument();
    expect(admin.getAccount).toHaveBeenCalledTimes(2);
    expect(auth.refreshUser).not.toHaveBeenCalled();
    expect(router.push).not.toHaveBeenCalled();
  });

  it('refreshes the administrator themself, whose own access it may have changed', async () => {
    auth.state.user.id = '01WITHDRAWN';
    vi.mocked(accounts.updateAccount).mockResolvedValue(withdrawn);
    open();
    await heading('Former Member');
    const dialog = ask('Approve access');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve access' }));
    await waitFor(() => expect(auth.refreshUser).toHaveBeenCalledOnce());
  });

  it('has no way for the administrator to take their own access away, and says why', async () => {
    const admins = { ...withdrawn, is_admin: true };
    vi.mocked(admin.getAccount).mockResolvedValue({
      ...admins,
      waitlist: { ...admins.waitlist, status: 'approved' },
    });
    open();
    await heading(/^Former Member/);
    expect(screen.getByRole('button', { name: 'Change access' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'About Access' })).toBeNull();
    cleanup();
    auth.state.user.id = '01WITHDRAWN';
    open();
    await heading(/^Former Member/);
    expect(screen.queryByRole('button', { name: 'Change access' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'About Access' }));
    expect(await screen.findByText('You cannot take away your own access.')).toBeVisible();
  });

  it('goes back to the People view it was opened from, and only to People', async () => {
    open('01WITHDRAWN', 'status=revoked&state=active&q=former');
    expect(await screen.findByRole('link', { name: 'Users' })).toHaveAttribute(
      'href',
      '/admin/users?status=revoked&state=active&q=former',
    );
    cleanup();
    // What People does not offer drops out, as it does in People's own address.
    open('01WITHDRAWN', 'status=bogus&next=https://example.test');
    expect(await screen.findByRole('link', { name: 'Users' })).toHaveAttribute(
      'href',
      '/admin/users',
    );
  });

  it('says so when no account has the id', async () => {
    vi.mocked(admin.getAccount).mockRejectedValue(
      new APIError('not_found', 'No such account.', 404),
    );
    open();
    await heading('No such user');
    expect(screen.getByText('There is no account with this id.')).toBeInTheDocument();
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Change access' })).toBeNull();
  });

  it('offers no action before the account is read, and none where it cannot be', async () => {
    const reading = deferred<AccountEntry>();
    vi.mocked(admin.getAccount).mockReturnValue(reading.promise);
    open();
    expect(await heading('User')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change access' })).toBeNull();
    reading.reject(new Error('The account service is unavailable'));
    expect(await screen.findByText(/The account service is unavailable/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change access' })).toBeNull();
  });

  it("follows the administrator's language", async () => {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <UserPage />
      </LocaleProvider>,
    );
    await heading('Former Member');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByText('最近活动')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关于最近活动' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/^该账号最近一次登录/);
    expect(screen.getByRole('button', { name: '更改权限' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '用户' })).toBeInTheDocument();
    expect(await screen.findByRole('region', { name: '已连接的凭据' })).toHaveTextContent(
      'former-gh',
    );
    expect(document.body).not.toHaveTextContent(/Access withdrawn|Applied|Last 7 days/i);
  });
});

/** Somebody who waits for a decision. */
function applicant(id: string, overrides: Partial<AccountEntry> = {}): AccountEntry {
  const email = `${id}@${id}.example.test`;
  return {
    ...withdrawn,
    id,
    email,
    teams: [],
    waitlist: {
      status: 'pending',
      purpose: `What ${id} is for`,
      review_reason: null,
      version: 1,
      submitted_at: '2026-12-01T12:00:00Z',
      reviewed_at: null,
    },
    identity: { ...withdrawn.identity!, email, label: email, user_name: `Person ${id}` },
    ...overrides,
  };
}

describe('the page of somebody who waits for a decision', () => {
  const [ada, bo, cy] = [applicant('ada'), applicant('bo'), applicant('cy')];
  const waiting = (people: AccountEntry[], total = people.length) => {
    vi.mocked(accounts.listAccounts).mockResolvedValue({ accounts: people, total });
    vi.mocked(admin.getAccount).mockImplementation(async (id) => {
      const found = people.find((person) => person.id === id);
      if (!found) throw new APIError('not_found', 'No such account.', 404);
      return found;
    });
  };
  const step = (name: 'Previous' | 'Next') =>
    screen.getByRole('link', { name: `${name} person waiting` });

  it('shows what there is to decide by', async () => {
    waiting([ada]);
    vi.mocked(admin.listSignupDomains).mockResolvedValue(listed('ada.example.test'));
    open('ada', 'status=pending');
    await heading('Person ada');
    expect(within(screen.getByRole('banner')).getByText('Waiting for approval')).toBeVisible();
    expect(fact('Application', 'Applied').querySelector('time')).toHaveAttribute(
      'dateTime',
      '2026-12-01T12:00:00Z',
    );
    expect(fact('Application', 'Applied')).toHaveTextContent(/^\d+ days ago$/);
    expect(fact('Application', 'Verification')).toHaveTextContent('Identity verified');
    expect(fact('Application', 'Reason given')).toHaveTextContent('What ada is for');
    await waitFor(() =>
      expect(fact('Application', 'Domain')).toHaveTextContent(
        /^ada\.example\.test on the domain list$/,
      ),
    );
  });

  it.each([
    ['is not on the list', listed('example.org'), /not on the domain list$/],
    ['is all there is without a list', listed(), /^ada\.example\.test\s*$/],
  ])('says that the domain %s', async (_, domains, said) => {
    waiting([ada]);
    vi.mocked(admin.listSignupDomains).mockResolvedValue(domains);
    open('ada');
    await heading('Person ada');
    await waitFor(() => expect(admin.listSignupDomains).toHaveBeenCalled());
    await waitFor(() => expect(fact('Application', 'Domain')).toHaveTextContent(said));
  });

  it('goes through the people of the view it was opened from, and around', async () => {
    waiting([ada, bo, cy]);
    const from = 'status=pending&q=person&sort=last_login';
    open('ada', from);
    await heading('Person ada');
    const where = await screen.findByRole('navigation', { name: 'People waiting' });
    expect(where).toHaveTextContent('1 of 3 waiting');
    expect(accounts.listAccounts).toHaveBeenCalledWith(
      'pending',
      0,
      expect.any(AbortSignal),
      expect.objectContaining({ q: 'person', sort: 'last_login' }),
    );
    const page = (id: string) => `/admin/users/${id}?${new URLSearchParams({ from })}`;
    expect(step('Next')).toHaveAttribute('href', page('bo'));
    expect(step('Previous')).toHaveAttribute('href', page('cy'));
  });

  it('leaves out who cannot be decided, and does not go around where it has only a part', async () => {
    waiting([ada, applicant('held', { status: 'suspended' }), bo], 60);
    open('ada', 'status=pending');
    await heading('Person ada');
    expect(await screen.findByText('1 of 59 waiting')).toBeInTheDocument();
    expect(step('Next')).toHaveAttribute('href', expect.stringMatching(/^\/admin\/users\/bo\?/));
    expect(screen.queryByRole('link', { name: 'Previous person waiting' })).toBeNull();
  });

  it('has no way to others for the only one, nor for an account that does not wait', async () => {
    waiting([ada]);
    open('ada', 'status=pending');
    await heading('Person ada');
    await waitFor(() => expect(accounts.listAccounts).toHaveBeenCalled());
    expect(screen.queryByRole('navigation', { name: 'People waiting' })).toBeNull();
    cleanup();
    vi.mocked(accounts.listAccounts).mockClear();
    vi.mocked(admin.getAccount).mockResolvedValue(withdrawn);
    open();
    await heading('Former Member');
    expect(accounts.listAccounts).not.toHaveBeenCalled();
  });

  it('opens the next one once this one is decided, with the focus on the name', async () => {
    waiting([ada, bo, cy]);
    vi.mocked(accounts.updateAccount).mockResolvedValue(ada);
    const said = vi.spyOn(toast, 'success').mockReturnValue('');
    open('ada', 'status=pending');
    // The name has the focus after a move from one person to the next, not on every opening.
    expect(await heading('Person ada')).not.toHaveFocus();
    await screen.findByText('1 of 3 waiting');
    const dialog = ask('Approve access');
    expect(dialog).toHaveTextContent('Person ada ada@ada.example.test');
    // The answer for the list is on its way: until it comes, whoever is decided is out of it.
    vi.mocked(accounts.listAccounts).mockReturnValue(new Promise(() => {}));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve access' }));
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledExactlyOnceWith(
        `/admin/users/bo?${new URLSearchParams({ from: 'status=pending' })}`,
      ),
    );
    expect(accounts.updateAccount).toHaveBeenCalledExactlyOnceWith(
      ada,
      'approve',
      '',
      expect.any(AbortSignal),
    );
    expect(said).toHaveBeenCalledWith('Approved Person ada');
    said.mockRestore();
    cleanup();

    open('bo', 'status=pending');
    expect(await heading('Person bo')).toHaveFocus();
    expect(await screen.findByText('1 of 2 waiting')).toBeInTheDocument();
    // A question is open for nobody: each person is asked about anew.
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('opens the one before from the last of a part, and stays on the only one', async () => {
    waiting([ada, bo], 60);
    vi.mocked(accounts.updateAccount).mockResolvedValue(bo);
    open('bo', 'status=pending');
    await screen.findByText('2 of 60 waiting');
    fireEvent.click(
      within(ask('Decline application')).getByRole('button', { name: 'Decline application' }),
    );
    await waitFor(() =>
      expect(router.push).toHaveBeenCalledWith(expect.stringMatching(/^\/admin\/users\/ada\?/)),
    );
    cleanup();

    router.push.mockClear();
    waiting([ada]);
    open('ada', 'status=pending');
    await heading('Person ada');
    await waitFor(() => expect(accounts.listAccounts).toHaveBeenCalled());
    const reads = vi.mocked(admin.getAccount).mock.calls.length;
    fireEvent.click(within(ask('Approve access')).getByRole('button', { name: 'Approve access' }));
    await waitFor(() =>
      expect(vi.mocked(admin.getAccount).mock.calls.length).toBeGreaterThan(reads),
    );
    expect(router.push).not.toHaveBeenCalled();
  });

  it('gives the focus to the name where the buttons went with the decision', async () => {
    waiting([ada]);
    vi.mocked(accounts.updateAccount).mockResolvedValue(ada);
    open('ada', 'status=pending');
    await heading('Person ada');
    const dialog = ask('Approve access');
    vi.mocked(admin.getAccount).mockResolvedValue({
      ...ada,
      waitlist: { ...ada.waitlist, status: 'approved', version: 2 },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve access' }));
    const menu = await screen.findByRole('button', { name: 'Change access' });
    expect(await heading('Person ada')).toHaveFocus();

    // The menu stays, and keeps it.
    vi.mocked(admin.getAccount).mockResolvedValue({
      ...ada,
      is_admin: true,
      waitlist: { ...ada.waitlist, status: 'approved', version: 3 },
    });
    const grant = ask('Grant administrator');
    fireEvent.click(within(grant).getByRole('button', { name: 'Grant administrator' }));
    await screen.findByText('Admin');
    expect(menu).toHaveFocus();
  });

  it('stays on the person when the decision was refused', async () => {
    waiting([ada, bo]);
    vi.mocked(accounts.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    open('ada', 'status=pending');
    await screen.findByText('1 of 2 waiting');
    fireEvent.click(within(ask('Approve access')).getByRole('button', { name: 'Approve access' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Somebody changed this account/);
    expect(router.push).not.toHaveBeenCalled();
    // Read again behind the question, for whoever closes it and looks once more.
    await waitFor(() => expect(admin.getAccount).toHaveBeenCalledTimes(2));
  });

  const approved = {
    ...ada,
    waitlist: { ...ada.waitlist, status: 'approved' as const, version: 2 },
  };
  const press = (name: string) =>
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));

  it('opens nobody once the page was left before the answer, which a message still tells', async () => {
    waiting([ada, bo]);
    const [said, failed] = [vi.spyOn(toast, 'success'), vi.spyOn(toast, 'error')];
    for (const settle of [
      (answer: ReturnType<typeof deferred<AccountEntry>>) => answer.resolve(approved),
      (answer: ReturnType<typeof deferred<AccountEntry>>) =>
        answer.reject(new APIError('last_admin', 'Refused for a reason', 409)),
    ]) {
      const answer = deferred<AccountEntry>();
      vi.mocked(accounts.updateAccount).mockReturnValue(answer.promise);
      open('ada', 'status=pending');
      await screen.findByText('1 of 2 waiting');
      ask('Approve access');
      press('Approve access');
      cleanup();
      settle(answer);
      await answer.promise.catch(() => undefined);
    }
    await waitFor(() => expect(failed).toHaveBeenCalledWith('Person ada: Refused for a reason'));
    expect(said).toHaveBeenCalledExactlyOnceWith('Approved Person ada');
    expect(router.push).not.toHaveBeenCalled();
    said.mockRestore();
    failed.mockRestore();
  });

  it('warns in the question too of others with the same name, without a way out while it is sent', async () => {
    const same = { id: 'root', label: 'root@example.test', is_admin: true };
    waiting([{ ...ada, same_name: { total: 1, accounts: [same] } }]);
    vi.mocked(accounts.updateAccount).mockReturnValue(new Promise(() => {}));
    open('ada', 'status=pending');
    await heading('Person ada');
    const dialog = ask('Approve access');
    expect(dialog).toHaveTextContent(/Person ada.*root@example\.test/);
    expect(within(dialog).getByRole('link', { name: 'root@example.test' })).toBeInTheDocument();
    press('Approve access');
    expect(within(dialog).queryByRole('link')).toBeNull();
    expect(dialog).toHaveTextContent('root@example.test');
  });

  it('stays after a decision while something is not saved, with the others one press away', async () => {
    waiting([ada, bo, cy]);
    vi.mocked(accounts.updateAccount).mockResolvedValue(approved);
    open('ada', 'status=pending');
    await screen.findByText('1 of 3 waiting');
    const note = screen.getByRole('textbox', { name: 'Note for administrators' });
    fireEvent.change(note, { target: { value: 'Met at the workshop' } });
    ask('Approve access');
    vi.mocked(admin.getAccount).mockResolvedValue(approved);
    press('Approve access');
    await screen.findByRole('button', { name: 'Change access' });
    expect(router.push).not.toHaveBeenCalled();
    expect(note).toHaveValue('Met at the workshop');
    expect(screen.getByRole('navigation', { name: 'People waiting' })).toHaveTextContent(
      '2 more waiting',
    );
    expect(step('Previous')).toHaveAttribute('href', expect.stringMatching(/\/cy\?/));

    fireEvent.click(step('Next'));
    const question = await screen.findByRole('dialog', { name: 'Leave without saving?' });
    expect(question).toHaveTextContent('Not saved: Note for administrators.');
    press('Stay');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(note).toHaveValue('Met at the workshop');
    // Written back as it was, there is nothing to lose.
    fireEvent.change(note, { target: { value: '' } });
    const followed = vi.fn((event: Event) => event.preventDefault());
    step('Next').addEventListener('click', followed);
    fireEvent.click(step('Next'));
    expect(followed).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('says who decided before, for somebody who applies again', async () => {
    // The new application has cleared when and why. The Audit log has both.
    const again = { ...ada, reviewed_by: 'an-operator' };
    waiting([again]);
    open('ada', 'status=pending');
    await heading('Person ada');
    expect(fact('Application', 'Decided before')).toHaveTextContent(/^by\s*an-operator$/);
    const history = screen.getByRole('region', { name: 'History' });
    const rows = within(history).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^AppliedWhat ada is for/),
      expect.stringMatching(/^Decided before\s*by\s*an-operator$/),
    ]);
    expect(within(history).getByRole('link', { name: 'Audit log' })).toHaveAttribute(
      'href',
      '/admin/audit?user=ada',
    );
    cleanup();

    // So it is where that application was taken back, for an address that is not proven any more.
    waiting([{ ...again, waitlist: { ...again.waitlist, status: 'not_applied' } }]);
    open('ada');
    await heading('Person ada');
    expect(screen.getByRole('region', { name: 'History' })).toHaveTextContent(
      /Decided before\s*by\s*an-operator/,
    );
    cleanup();
    waiting([bo]);
    open('bo', 'status=pending');
    await heading('Person bo');
    expect(document.body).not.toHaveTextContent('Decided before');
  });

  it('has no Decline for a listed administrator who applies, and says why beside the state', async () => {
    const listedAda = { ...ada, admin_by_setting: true };
    waiting([listedAda, bo]);
    open('ada', 'status=pending');
    await screen.findByText('1 of 2 waiting');
    expect(screen.getByRole('button', { name: 'Approve access' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Decline' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'About Access' }));
    expect(await screen.findByText(/^To take its access or administration away/)).toBeVisible();
  });

  it('gives the focus to the name once the question closes, where a conflict took its button', async () => {
    waiting([ada]);
    vi.mocked(accounts.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    open('ada', 'status=pending');
    await heading('Person ada');
    screen.getByRole('button', { name: 'Approve access' }).focus();
    ask('Approve access');
    vi.mocked(admin.getAccount).mockResolvedValue(approved);
    press('Approve access');
    await screen.findByRole('button', { name: 'Change access', hidden: true });
    press('Cancel');
    expect(await heading('Person ada')).toHaveFocus();
  });

  const lost = () => new APIError('NETWORK_ERROR', 'Failed to fetch');

  it('says what the account is now once an answer was lost, and never that nothing was done', async () => {
    waiting([ada]);
    vi.mocked(accounts.updateAccount).mockRejectedValue(lost());
    open('ada', 'status=pending');
    await heading('Person ada');
    ask('Approve access');
    press('Approve access');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The answer was lost. Person ada is now: Waiting.',
    );
    // The first may arrive after that, and the second is refused because it did.
    vi.mocked(accounts.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    vi.mocked(admin.getAccount).mockResolvedValue(approved);
    press('Approve access');
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'The answer was lost. Person ada is now: Approved.',
      ),
    );
    expect(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Approve access' }),
    ).toBeDisabled();
    expect(router.push).not.toHaveBeenCalled();
  });

  it('waits 30 seconds for an answer, and says where the account cannot be read either', async () => {
    waiting([ada]);
    vi.mocked(accounts.updateAccount).mockImplementation(
      (_account, _action, _reason, signal) =>
        new Promise((_resolve, reject) =>
          signal!.addEventListener('abort', () => reject(new Error('aborted'))),
        ),
    );
    open('ada', 'status=pending');
    await heading('Person ada');
    ask('Approve access');
    vi.useFakeTimers();
    try {
      press('Approve access');
      vi.mocked(admin.getAccount).mockRejectedValue(lost());
      await act(() => vi.advanceTimersByTimeAsync(ANSWER_MS - 1));
      expect(screen.queryByRole('alert')).toBeNull();
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(within(screen.getByRole('dialog')).getByRole('alert')).toHaveTextContent(
        'The answer was lost, and the account cannot be read. It may have been done.',
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('has Suspend and Close in the small menu, and no Approve for an unverified address', async () => {
    const unverified = applicant('dee', {
      email_verified: false,
      identity: { ...withdrawn.identity!, email_verified: false, identity_verified: false },
    });
    waiting([unverified]);
    open('dee', 'status=pending');
    await screen.findByRole('button', { name: 'Decline' });
    expect(fact('Application', 'Verification')).toHaveTextContent('Email unverified');
    expect(screen.queryByRole('button', { name: 'Approve access' })).toBeNull();
    expect(offered()).toEqual(['Suspend account', 'Close account']);
  });
});

describe('the domain list', () => {
  const entry = (domain: string, is_wildcard = false) =>
    ({ domain, is_wildcard }) as admin.SignupDomains['domains'][number];
  it('has a domain itself, or under a wildcard only the ones below', () => {
    expect(onDomainList('example.test', [entry('example.test')])).toBe(true);
    expect(onDomainList('cs.example.test', [entry('example.test')])).toBe(false);
    expect(onDomainList('cs.example.test', [entry('example.test', true)])).toBe(true);
    expect(onDomainList('example.test', [entry('example.test', true)])).toBe(false);
    expect(onDomainList('badexample.test', [entry('example.test', true)])).toBe(false);
  });
});
