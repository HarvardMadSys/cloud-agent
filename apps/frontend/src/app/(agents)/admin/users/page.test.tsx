// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/accounts';
import type { AccountEntry } from '@/lib/api/accounts';
import { AUTH_EXPIRED_EVENT } from '@/lib/api/client';
import { APIError } from '@/lib/utils/errors';
import { chooseOption } from '@/components/ui/__tests__/select';
import { accountAdminEn } from '@/lib/i18n/dictionaries/accountAdmin';
import toast from 'react-hot-toast';
import { deferred } from '@/test/deferred';
import { openAbout } from '../aboutTestFixtures';
import { ANSWER_MS } from './answer';
import { COUNT_VIEWS, FILTERS, STATES } from './options';
import PeoplePage from './page';
import { defaultRunningTurns } from '@/test/accounts';

const auth = vi.hoisted(() => ({
  state: { user: { id: 'admin' } },
  refreshUser: vi.fn(),
}));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => auth.state.user.id,
}));
vi.mock('@/lib/api/accounts', () => ({ listAccounts: vi.fn(), updateAccount: vi.fn() }));
// The filters live in the address bar; the page writes them with replaceState.
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));

type Listed = Awaited<ReturnType<typeof api.listAccounts>>;

function person(id: string, overrides: Partial<AccountEntry> = {}): AccountEntry {
  const email = `${id}@example.test`;
  return {
    id,
    email,
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: {
      status: 'pending',
      purpose: `What ${id} is for`,
      review_reason: null,
      version: 4,
      submitted_at: '2026-10-28T00:00:00Z',
      reviewed_at: null,
    },
    created_at: '2026-10-28T12:00:00Z',
    running_turns: defaultRunningTurns,
    identity: {
      locale: null,
      email,
      email_verified: true,
      login_name: null,
      phone: null,
      has_password: true,
      identity_verified: true,
      user_name: id[0].toUpperCase() + id.slice(1),
      label: email,
    },
    ...overrides,
  };
}
const approved = (id: string, overrides: Partial<AccountEntry> = {}) =>
  person(id, { waitlist: { ...person(id).waitlist, status: 'approved' }, ...overrides });

const lists = (accounts: AccountEntry[], rest: Partial<Listed> = {}) =>
  vi.mocked(api.listAccounts).mockResolvedValue({ accounts, total: accounts.length, ...rest });
const at = (query: string) => window.history.replaceState(null, '', `/admin/users${query}`);
const rowOf = (name: string) => screen.getByRole('link', { name }).closest('tr')!;
const cells = (name: string) =>
  within(rowOf(name))
    .getAllByRole('cell')
    .map((cell) => cell.textContent);
const headings = () => screen.getAllByRole('columnheader').map((cell) => cell.textContent);
const views = () => screen.getByRole('group', { name: 'Show' });
const bar = () => screen.findByRole('group', { name: /selected$/ });

async function openFilters() {
  fireEvent.click(await screen.findByRole('button', { name: /^Sort and filter/ }));
  return within(await screen.findByRole('dialog', { name: 'Sort and filter' }));
}

beforeEach(() => {
  vi.resetAllMocks();
  at('');
  window.localStorage.clear();
  lists([person('user')]);
  auth.refreshUser.mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the list', () => {
  const lead = approved('lead', {
    is_admin: true,
    last_login_at: '2025-12-11T12:00:00Z',
    last_active_at: '2025-12-19T12:00:00Z',
    teams: [
      { id: 'team-lab', name: 'Lab', role: 'owner' },
      { id: 'team-side', name: 'Side project', role: 'admin' },
      { id: 'team-third', name: 'Third', role: 'member' },
    ],
  });

  it('has everyone, newest first, each with its states, teams and days', async () => {
    lists([lead, person('user', { status: 'suspended' })]);
    render(<PeoplePage />);
    const name = await screen.findByRole('link', { name: 'Lead' });
    expect(api.listAccounts).toHaveBeenCalledWith('', 0, expect.any(AbortSignal), {
      accountStatus: '',
      q: '',
      sort: 'created',
      team: '',
    });
    expect(headings()).toEqual(['User', 'Access', 'Account', 'Teams', 'Last active', 'Joined']);
    expect(name.closest('th')).toHaveTextContent(/^LeadAdminlead@example\.test/);
    const [access, account, teams, active, joined] = cells('Lead');
    expect([access, account]).toEqual(['Approved', 'Active']);
    expect(teams).toBe('Lab+2 more');
    expect(active).toMatch(/^19 Dec 2025, \d\d:\d\d$/);
    expect(joined).toMatch(/^28 Oct/);
    expect(cells('User').slice(1, 4)).toEqual(['Suspended', 'None', 'Never']);
    // The role is named for a screen reader and on hover, as are the teams that are only counted.
    const lab = screen.getByRole('link', { name: 'Lab (owner)' });
    expect(lab).toHaveAttribute('href', '/admin/users/teams/team-lab');
    expect(screen.getByText('+2 more')).toHaveAttribute('title', 'Side project (admin), Third');
    // What it counts is behind an (i), which is no part of the column's name.
    const column = screen.getByRole('columnheader', { name: /^Last active$/ });
    expect(within(column).getByRole('button', { name: 'About Last active' })).toBeInTheDocument();
    expect(openAbout('Last active')).toHaveTextContent(/^When this account last signed in/);
    expect(screen.getByText('2 accounts')).toBeInTheDocument();
  });

  it('says Withdrawn only of an active account, as its view and its filter do', async () => {
    const withdrawn = (id: string, status: AccountEntry['status']) =>
      person(id, { status, waitlist: { ...person(id).waitlist, status: 'revoked' } });
    lists([
      withdrawn('former', 'active'),
      withdrawn('paused', 'suspended'),
      withdrawn('gone', 'deleted'),
      person('applied', { status: 'suspended' }),
    ]);
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'Former' });
    const states = (name: string) => cells(name).slice(0, 2);
    expect(states('Former')).toEqual(['Withdrawn', 'Active']);
    expect(states('Paused')).toEqual(['None', 'Suspended']);
    expect(states('Gone')).toEqual(['None', 'Closed']);
    // What suspending leaves as it was is said still.
    expect(states('Applied')[0]).toMatch(/^Waiting/);
    expect(states('Applied')[1]).toBe('Suspended');
  });

  it('shows the last sign-in while it is ordered by it', async () => {
    lists([lead, person('user')]);
    render(<PeoplePage />);
    chooseOption(
      (await openFilters()).getByRole('combobox', { name: 'Sort' }),
      'Recently signed in',
    );
    await waitFor(() => expect(window.location.search).toBe('?sort=last_login'));
    await waitFor(() => expect(headings().at(-1)).toBe('Last sign-in'));
    expect(cells('Lead').at(-1)).toMatch(/^11 Dec 2025/);
    expect(cells('User').at(-1)).toBe('Never');
  });

  it("opens the account's page, from its name or its row, with the view to go back to", async () => {
    at('?status=revoked&state=active&q=lead');
    lists([lead]);
    render(<PeoplePage />);
    const name = await screen.findByRole('link', { name: 'Lead' });
    expect(name).toHaveAttribute(
      'href',
      '/admin/users/lead?from=status%3Drevoked%26state%3Dactive%26q%3Dlead',
    );
    const opened = vi.fn((event: Event) => event.preventDefault());
    name.addEventListener('click', opened);
    const lab = screen.getByRole('link', { name: 'Lab (owner)' });
    lab.addEventListener('click', (event) => event.preventDefault());
    fireEvent.click(lab);
    expect(opened).not.toHaveBeenCalled();
    fireEvent.click(within(rowOf('Lead')).getByText('Approved'));
    expect(opened).toHaveBeenCalledTimes(1);

    fireEvent.click(within(views()).getByRole('button', { name: /All/ }));
    await waitFor(() => expect(window.location.search).toBe('?q=lead'));
    expect(await screen.findByRole('link', { name: 'Lead' })).toHaveAttribute(
      'href',
      '/admin/users/lead?from=q%3Dlead',
    );
  });

  it('calls an account without a name Unnamed user, beside its email or else its id', async () => {
    const identity = { ...person('x').identity!, user_name: null };
    lists([
      person('unnamed', { identity: { ...identity, label: 'unnamed@example.test' } }),
      person('01BARE', { email: null, identity: { ...identity, email: null, label: '01BARE' } }),
    ]);
    render(<PeoplePage />);
    const user = (label: string) => screen.getByRole('link', { name: label }).closest('th')!;
    await screen.findByText('unnamed@example.test');
    expect(user('Unnamed user (unnamed@example.test)')).toHaveTextContent(
      /^Unnamed userunnamed@example\.test/,
    );
    expect(user('Unnamed user (01BARE)')).toHaveTextContent(/^Unnamed user01BARE/);
    // The id, where it is all there is, reads as one.
    expect(screen.getByText('01BARE')).toHaveClass('font-mono');
  });

  it('marks an email that is not verified, also in a compact row', async () => {
    lists([
      person('user', { identity: { ...person('user').identity!, identity_verified: false } }),
    ]);
    render(<PeoplePage />);
    expect(await screen.findByText('Email unverified')).toBeInTheDocument();
    chooseOption((await openFilters()).getByRole('combobox', { name: 'Density' }), 'Compact');
    expect(screen.queryByText('user@example.test')).toBeNull();
    expect(screen.getByText('Email unverified')).toBeInTheDocument();
  });

  it('keeps the chosen density in this browser, comfortable unless chosen', async () => {
    render(<PeoplePage />);
    expect(await screen.findByText('user@example.test')).toBeInTheDocument();
    chooseOption((await openFilters()).getByRole('combobox', { name: 'Density' }), 'Compact');
    expect(screen.queryByText('user@example.test')).toBeNull();
    expect(window.localStorage.getItem('agents.admin.users.density')).toBe('compact');
    // It leaves no account out, so nothing says that a filter is on.
    expect(screen.getByRole('button', { name: 'Sort and filter' })).toBeInTheDocument();
    cleanup();
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'User' });
    expect(screen.queryByText('user@example.test')).toBeNull();
  });

  it('reads more accounts under those shown, and lists one that comes twice once', async () => {
    vi.mocked(api.listAccounts)
      .mockResolvedValueOnce({ accounts: [person('ada'), person('bo')], total: 3 })
      // Another account was made meanwhile, so the second page starts one place earlier.
      .mockResolvedValueOnce({ accounts: [person('bo'), person('cy')], total: 4 });
    render(<PeoplePage />);
    expect(await screen.findByText('2 of 3 accounts')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show more accounts' }));
    expect(await screen.findByRole('link', { name: 'Cy' })).toBeInTheDocument();
    expect(api.listAccounts).toHaveBeenLastCalledWith(
      '',
      2,
      expect.any(AbortSignal),
      expect.objectContaining({ q: '' }),
    );
    expect(screen.getAllByRole('link', { name: 'Bo' })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Show more accounts' })).toBeNull();
  });

  it('keeps the rows when they cannot be read again, and says so', async () => {
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'User' });
    vi.mocked(api.listAccounts).mockRejectedValue(new APIError('down', 'The service is down.'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/^Could not refresh\. Showing/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'User' })).toBeInTheDocument();
  });

  it('leads to the sign-up rules, and to the lists beside this one', async () => {
    render(<PeoplePage />);
    expect(await screen.findByRole('link', { name: 'Sign-up rules' })).toHaveAttribute(
      'href',
      '/admin/settings/sign-in',
    );
    const tabs = screen.getByRole('navigation', { name: 'Users views' });
    expect(within(tabs).getByRole('link', { name: 'People' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(tabs).getByRole('link', { name: 'Announcements' })).toHaveAttribute(
      'href',
      '/admin/users/announcements',
    );
  });
});

describe('the views and filters', () => {
  it('count the accounts of each view, and keep the one shown in the address', async () => {
    lists([person('user')], {
      counts: {
        all: 9,
        'admission:pending': 1,
        // Suspending or closing an account withdraws its access too; those accounts have views of
        // their own, so Withdrawn counts the active ones.
        'admission:revoked': 3,
        'admission:revoked,status:active': 1,
        'status:deleted': 2,
      },
    });
    render(<PeoplePage />);
    const button = (name: RegExp) => within(views()).getByRole('button', { name });
    await waitFor(() => expect(button(/All/)).toHaveTextContent(/^All ?9$/));
    expect(button(/Withdrawn/)).toHaveTextContent(/^Withdrawn ?1$/);
    expect(button(/Closed/)).toHaveTextContent(/^Closed ?2$/);
    expect(button(/Suspended/)).toHaveTextContent(/^Suspended ?0$/);
    fireEvent.click(button(/Withdrawn/));
    await waitFor(() => expect(window.location.search).toBe('?status=revoked&state=active'));
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenLastCalledWith(
        'revoked',
        0,
        expect.any(AbortSignal),
        expect.objectContaining({ accountStatus: 'active' }),
      ),
    );
    expect(button(/Withdrawn/)).toHaveAttribute('aria-pressed', 'true');
    // The view says it already, so no filter is named under the bar.
    expect(screen.queryByRole('button', { name: /^Remove the filter/ })).toBeNull();
  });

  const nameOf = (options: typeof FILTERS | typeof STATES, value: string) =>
    accountAdminEn[options.find((option) => option.value === value)!.label];

  it.each([
    ['', ''],
    ['pending', ''],
    ['', 'suspended'],
    ['approved', 'suspended'],
    ['revoked', 'active'],
    ['not_applied', 'deleted'],
  ] as const)('open status "%s" with state "%s" from an address', async (status, state) => {
    const query = new URLSearchParams({
      ...(status && { status }),
      ...(state && { state }),
    }).toString();
    at(query && `?${query}`);
    render(<PeoplePage />);
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenCalledWith(
        status,
        0,
        expect.any(AbortSignal),
        expect.objectContaining({ accountStatus: state }),
      ),
    );
    expect(window.location.search).toBe(query && `?${query}`);
    // A view is pressed only when it is exactly what is applied; else both are named as filters.
    const view = COUNT_VIEWS.find((item) => item.status === status && item.state === state);
    expect(
      within(views())
        .queryAllByRole('button', { pressed: true })
        .map((button) => button.textContent?.trim()),
    ).toEqual(view ? [accountAdminEn[view.label as keyof typeof accountAdminEn]] : []);
    expect(screen.queryAllByRole('button', { name: /^Remove the filter/ })).toHaveLength(
      view ? 0 : 2,
    );
    const panel = await openFilters();
    expect(panel.getByRole('combobox', { name: 'Access' })).toHaveTextContent(
      nameOf(FILTERS, status),
    );
    expect(panel.getByRole('combobox', { name: 'Account state' })).toHaveTextContent(
      nameOf(STATES, state),
    );
  });

  it.each([
    ['?status=revoked', '?status=revoked&state=active', 'revoked', 'active'],
    ['?status=revoked&state=suspended', '?state=suspended', '', 'suspended'],
  ])('read the address %s as %s', async (address, _query, status, state) => {
    at(address);
    render(<PeoplePage />);
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenCalledWith(
        status,
        0,
        expect.any(AbortSignal),
        expect.objectContaining({ accountStatus: state }),
      ),
    );
    expect(api.listAccounts).toHaveBeenCalledOnce();
    const [pressed] = within(views()).getAllByRole('button', { pressed: true });
    expect(pressed).toHaveTextContent(status ? 'Withdrawn' : 'Suspended');
  });

  it('take Withdrawn as the view does, with active accounts alone', async () => {
    render(<PeoplePage />);
    const panel = await openFilters();
    const status = panel.getByRole('combobox', { name: 'Access' });
    const state = panel.getByRole('combobox', { name: 'Account state' });
    chooseOption(status, 'Withdrawn');
    await waitFor(() => expect(window.location.search).toBe('?status=revoked&state=active'));
    chooseOption(state, 'Suspended');
    await waitFor(() => expect(window.location.search).toBe('?state=suspended'));
    expect(status).toHaveTextContent('All accounts');
  });

  it.each([
    ['', '?'],
    ['Suspended', '?state=suspended'],
    ['Active', '?state=active'],
  ])('take back with Withdrawn the state that it had set, from "%s"', async (chosen, before) => {
    render(<PeoplePage />);
    const panel = await openFilters();
    const status = panel.getByRole('combobox', { name: 'Access' });
    const state = panel.getByRole('combobox', { name: 'Account state' });
    const address = (query: string) =>
      waitFor(() => expect(`?${window.location.search.slice(1)}`).toBe(query));
    if (chosen) chooseOption(state, chosen);
    await address(before);
    chooseOption(status, 'Withdrawn');
    await address('?status=revoked&state=active');
    chooseOption(status, 'All accounts');
    await address(before);
    // The view of that name is a choice of its own, which leaves nothing behind either.
    fireEvent.click(within(views()).getByRole('button', { name: /Withdrawn/ }));
    await address('?status=revoked&state=active');
    chooseOption(status, 'Declined');
    await address('?status=rejected');
  });

  it('forget with Clear the state from before Withdrawn', async () => {
    at('?state=suspended&team=team-lab&q=lead');
    const { rerender } = render(<PeoplePage />);
    const panel = await openFilters();
    const status = panel.getByRole('combobox', { name: 'Access' });
    const state = () => new URLSearchParams(window.location.search).get('state');
    chooseOption(status, 'Withdrawn');
    await waitFor(() => expect(state()).toBe('active'));
    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    await waitFor(() => expect(window.location.search).toBe(''));
    // A link to Withdrawn did not choose it over another state.
    at('?status=revoked&state=active');
    rerender(<PeoplePage />);
    await waitFor(() => expect(status).toHaveTextContent('Withdrawn'));
    chooseOption(status, 'All accounts');
    await waitFor(() => expect(status).toHaveTextContent('All accounts'));
    await waitFor(() => expect(state()).toBeNull());
  });

  it('reach every status with every state, each leaving the other', async () => {
    render(<PeoplePage />);
    const panel = await openFilters();
    const status = panel.getByRole('combobox', { name: 'Access' });
    const state = panel.getByRole('combobox', { name: 'Account state' });
    for (const chosenStatus of FILTERS)
      for (const chosenState of STATES) {
        chooseOption(status, nameOf(FILTERS, chosenStatus.value));
        chooseOption(state, nameOf(STATES, chosenState.value));
        // Withdrawn is said of active accounts alone.
        const contradicts = chosenStatus.value === 'revoked' && chosenState.value !== 'active';
        await waitFor(() =>
          expect(api.listAccounts).toHaveBeenLastCalledWith(
            contradicts ? '' : chosenStatus.value,
            0,
            expect.any(AbortSignal),
            expect.objectContaining({ accountStatus: chosenState.value }),
          ),
        );
      }
  });

  it('open the members of a team from a link, and everyone again on request', async () => {
    at('?team=team-lab&q=lead');
    lists([approved('lead', { teams: [{ id: 'team-lab', name: 'Lab', role: 'owner' }] })]);
    render(<PeoplePage />);
    const remove = await screen.findByRole('button', { name: 'Remove the filter Team' });
    await waitFor(() => expect(remove.parentElement).toHaveTextContent('Lab'));
    expect(screen.getByRole('searchbox', { name: 'Search accounts' })).toHaveValue('lead');
    expect(api.listAccounts).toHaveBeenCalledWith(
      '',
      0,
      expect.any(AbortSignal),
      expect.objectContaining({ q: 'lead', team: 'team-lab' }),
    );
    fireEvent.click(remove);
    await waitFor(() => expect(window.location.search).toBe('?q=lead'));
  });

  it('write a search to the address once typing pauses', async () => {
    // The clock still runs, but the pause need not be waited out.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    render(<PeoplePage />);
    fireEvent.change(await screen.findByRole('searchbox', { name: 'Search accounts' }), {
      target: { value: ' user@ ' },
    });
    expect(window.location.search).toBe('');
    await act(() => vi.advanceTimersByTimeAsync(300));
    await waitFor(() => expect(window.location.search).toBe('?q=user%40'));
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenLastCalledWith(
        '',
        0,
        expect.any(AbortSignal),
        expect.objectContaining({ q: 'user@' }),
      ),
    );
  });

  it('are all cleared together', async () => {
    at('?status=pending&team=team-lab&q=lead');
    lists([]);
    render(<PeoplePage />);
    expect(await screen.findByText('No accounts match')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Clear filters' })[0]);
    await waitFor(() => expect(window.location.search).toBe(''));
    expect(screen.getByRole('searchbox', { name: 'Search accounts' })).toHaveValue('');
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenLastCalledWith('', 0, expect.any(AbortSignal), {
        accountStatus: '',
        q: '',
        sort: 'created',
        team: '',
      }),
    );
  });
});

describe('deciding several applications', () => {
  const ada = person('ada');
  const bo = person('bo');
  const cy = person('cy');
  const tick = (name: string) =>
    fireEvent.click(screen.getByRole('checkbox', { name: `Select ${name}@example.test` }));
  const question = () => within(screen.getByRole('dialog'));
  const named = () =>
    question()
      .getAllByRole('listitem')
      .map((item) => item.querySelector('p')!.textContent);

  async function open(accounts = [ada, bo, cy]) {
    at('?status=pending');
    lists(accounts);
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'Ada' });
  }
  /** Whom each request was about, and what it asked for. */
  const sent = () => vi.mocked(api.updateAccount).mock.calls.map((call) => call.slice(0, 3));
  const choose = async (decision: 'Approve' | 'Decline') =>
    fireEvent.click(within(await bar()).getByRole('button', { name: decision }));

  it('is offered only where every row is one that waits', async () => {
    lists([ada]);
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'Ada' });
    expect(screen.queryByRole('checkbox')).toBeNull();
    fireEvent.click(within(views()).getByRole('button', { name: /Waiting/ }));
    expect(await screen.findByRole('checkbox', { name: 'Select all' })).toBeInTheDocument();
  });

  it('says of whom somebody decided before', async () => {
    const again: AccountEntry = {
      ...bo,
      id: 'again',
      reviewed_by: 'an-operator',
      identity: { ...bo.identity!, user_name: 'Dan', label: 'dan@example.test' },
    };
    await open([again, ada]);
    await screen.findByRole('link', { name: 'Dan' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Approve');
    const [first, second] = question().getAllByRole('listitem');
    expect(first).toHaveTextContent(/Decided before by\s*an-operator$/);
    expect(second).not.toHaveTextContent('Decided before');
  });

  it('leaves a listed administrator out of those declined, and says why', async () => {
    const always: AccountEntry = { ...ada, admin_by_setting: true };
    await open([always, bo]);
    await screen.findByRole('link', { name: 'Ada' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Decline');
    const left = question().getByRole('region', { name: 'Not included' });
    expect(within(left).getByRole('listitem')).toHaveTextContent(
      /^Ada ada@example\.test.*first remove its email from Always administrators/,
    );
    expect(question().getByRole('button', { name: /^Decline/ })).toBeEnabled();
  });

  it('names those ticked, and approves them and nobody else, each at the version ticked', async () => {
    vi.mocked(api.updateAccount).mockResolvedValue(ada);
    await open();
    tick('ada');
    tick('cy');
    await choose('Approve');
    expect(named()).toEqual(['Ada ada@example.test', 'Cy cy@example.test']);
    // What a review of one would show: the reason each gave.
    expect(question().getByText('What ada is for')).toBeInTheDocument();
    expect(api.updateAccount).not.toHaveBeenCalled();
    lists([bo]);
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 2 people' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(sent()).toEqual([
      [ada, 'approve', ''],
      [cy, 'approve', ''],
    ]);
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Ada' })).toBeNull());
    expect(screen.queryByRole('group', { name: /selected$/ })).toBeNull();
  });

  // Refresh is under the bar for ticked rows, but a read can still come, as after a failed one.
  const refresh = () =>
    fireEvent.click(screen.getByRole('button', { name: 'Refresh', hidden: true }));

  it('acts on what was ticked, not on what a later read put in its place', async () => {
    await open();
    tick('ada');
    tick('bo');
    // Both applied again meanwhile, with other words.
    const later = (account: AccountEntry) => ({
      ...account,
      waitlist: { ...account.waitlist, version: 9, purpose: 'Something else' },
    });
    lists([later(ada), later(bo), cy, person('dee')]);
    refresh();
    await screen.findByRole('link', { name: 'Dee' });
    expect(await bar()).toHaveTextContent('2 selected');
    // Ticking all of them again takes the others alone.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    tick('cy');
    tick('dee');
    expect(await bar()).toHaveTextContent('2 selected');
    await choose('Approve');
    expect(named()).toEqual(['Ada ada@example.test', 'Bo bo@example.test']);
    vi.mocked(api.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 2 people' }));
    // The server refuses both, since neither is what was ticked, and each is named with why.
    await screen.findByRole('dialog', { name: 'Approved 0 people' });
    expect(vi.mocked(api.updateAccount).mock.calls.map(([account]) => account)).toEqual([ada, bo]);
    expect(question().getAllByText('This account changed after it was selected.')).toHaveLength(2);
  });

  it('starts with none in another view, and when the page is opened again', async () => {
    await open();
    tick('ada');
    await bar();
    act(() => at('?status=pending&q=bo'));
    cleanup();
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'Ada' });
    expect(screen.queryByRole('group', { name: /selected$/ })).toBeNull();
    tick('ada');
    fireEvent.click(
      within(screen.getByRole('group', { name: 'Show', hidden: true })).getByRole('button', {
        name: /All/,
        hidden: true,
      }),
    );
    await waitFor(() => expect(screen.queryByRole('checkbox')).toBeNull());
    fireEvent.click(within(views()).getByRole('button', { name: /Waiting/ }));
    expect(await screen.findByRole('checkbox', { name: /^Select ada/ })).not.toBeChecked();
    expect(screen.queryByRole('group', { name: /selected$/ })).toBeNull();
  });

  it('ticks all that are shown, and keeps them while more are read', async () => {
    at('?status=pending');
    vi.mocked(api.listAccounts)
      .mockResolvedValueOnce({ accounts: [ada, bo], total: 3 })
      .mockResolvedValueOnce({ accounts: [cy], total: 3 });
    render(<PeoplePage />);
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all' }));
    fireEvent.click(screen.getByRole('button', { name: 'Show more accounts' }));
    await screen.findByRole('link', { name: 'Cy' });
    expect(await bar()).toHaveTextContent('2 selected');
    expect(screen.getByRole('checkbox', { name: /^Select cy/ })).not.toBeChecked();
    await choose('Decline');
    expect(named()).toEqual(['Ada ada@example.test', 'Bo bo@example.test']);
  });

  it('leaves out an account whose email is not verified, and says so', async () => {
    const eve = person('eve', {
      identity: { ...person('eve').identity!, identity_verified: false },
      same_name: null,
    });
    vi.mocked(api.updateAccount).mockResolvedValue(ada);
    await open([ada, eve]);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Approve');
    const out = question().getByRole('region', { name: 'Not included' });
    expect(out).toHaveTextContent('Eve eve@example.testEmail unverified');
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 1 person' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(sent()).toEqual([[ada, 'approve', '']]);
  });

  it('says whose name an applicant took', async () => {
    const taken = {
      total: 1,
      accounts: [{ id: 'lead', label: 'lead@example.test', is_admin: true }],
    };
    await open([{ ...ada, same_name: taken }, bo]);
    tick('ada');
    await choose('Approve');
    expect(question().getByText('Another account already has the name “Ada”:')).toBeInTheDocument();
  });

  it('declines with one reason for all, in red, and with Cancel focused', async () => {
    vi.mocked(api.updateAccount).mockResolvedValue(ada);
    await open();
    tick('ada');
    tick('bo');
    await choose('Decline');
    await waitFor(() => expect(question().getByRole('button', { name: 'Cancel' })).toHaveFocus());
    fireEvent.change(
      question().getByRole('textbox', { name: 'Reason shown to each applicant (optional)' }),
      { target: { value: ' Not this term ' } },
    );
    const yes = question().getByRole('button', { name: 'Decline 2 applications' });
    expect(yes).toHaveClass('ui-button-danger');
    fireEvent.click(yes);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(sent()).toEqual([
      [ada, 'reject', 'Not this term'],
      [bo, 'reject', 'Not this term'],
    ]);
  });

  it('does nothing on Cancel, and keeps what was ticked', async () => {
    await open();
    tick('ada');
    await choose('Approve');
    fireEvent.click(question().getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(api.updateAccount).not.toHaveBeenCalled();
    expect(await bar()).toHaveTextContent('1 selected');
  });

  it('sends each once, however often the button is pressed', async () => {
    const answer = deferred<AccountEntry>();
    vi.mocked(api.updateAccount).mockReturnValue(answer.promise);
    await open();
    tick('ada');
    await choose('Approve');
    const yes = question().getByRole('button', { name: 'Approve access for 1 person' });
    fireEvent.click(yes);
    fireEvent.click(yes);
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(api.updateAccount).toHaveBeenCalledTimes(1);
    await act(async () => answer.resolve(ada));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('takes a tick away again, and decides nothing for that one', async () => {
    vi.mocked(api.updateAccount).mockResolvedValue(ada);
    await open();
    tick('ada');
    tick('bo');
    tick('bo');
    expect(screen.getByRole('checkbox', { name: 'Select bo@example.test' })).not.toBeChecked();
    expect(await bar()).toHaveTextContent('1 selected');
    await choose('Approve');
    expect(named()).toEqual(['Ada ada@example.test']);
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 1 person' }));
    await waitFor(() => expect(sent()).toEqual([[ada, 'approve', '']]));
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    expect(screen.queryByRole('group', { name: /selected$/ })).toBeNull();
  });

  it('unticks those who have left the list, and says how many', async () => {
    await open([ada, bo, cy]);
    for (const name of ['ada', 'bo', 'cy']) tick(name);
    lists([ada, cy, person('dee')]);
    refresh();
    await screen.findByRole('link', { name: 'Dee' });
    const selected = await bar();
    expect(within(selected).getByRole('status')).toHaveTextContent('2 selected1 no longer waiting');
    await choose('Approve');
    expect(named()).toEqual(['Ada ada@example.test', 'Cy cy@example.test']);
    fireEvent.click(question().getByRole('button', { name: 'Cancel' }));
    // Until the next change of what is ticked.
    tick('dee');
    expect(await bar()).toHaveTextContent(/^3 selected(?!.*no longer)/);
    // Of all of them, it is still said, with nothing left to do but Clear.
    lists([person('eli')]);
    refresh();
    await screen.findByRole('link', { name: 'Eli' });
    const none = await bar();
    expect(none).toHaveTextContent('0 selected3 no longer waiting');
    expect(within(none).getAllByRole('button')).toHaveLength(1);
    fireEvent.click(within(none).getByRole('button', { name: 'Clear' }));
    expect(screen.queryByRole('group', { name: /selected$/ })).toBeNull();
  });

  it('keeps a tick on somebody whom newer ones pushed to the next page', async () => {
    at('?status=pending');
    vi.mocked(api.listAccounts)
      .mockResolvedValueOnce({ accounts: [ada, bo], total: 3 })
      .mockResolvedValue({ accounts: [person('new'), ada], total: 4 });
    render(<PeoplePage />);
    await screen.findByRole('link', { name: 'Bo' });
    tick('bo');
    refresh();
    await screen.findByRole('link', { name: 'New' });
    expect(within(await bar()).getByRole('status')).toHaveTextContent(/^1 selected$/);
    await choose('Approve');
    expect(named()).toEqual(['Bo bo@example.test']);
  });

  it('says why each is left out: a suspended account before an address not verified', async () => {
    const unverified = { ...person('x').identity!, identity_verified: false };
    const eve = person('eve', {
      status: 'suspended',
      identity: { ...unverified, user_name: 'Eve' },
    });
    await open([ada, eve]);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Decline');
    const out = question().getByRole('region', { name: 'Not included' });
    expect(out).toHaveTextContent(/Suspended$/);
    expect(out).not.toHaveTextContent('unverified');
  });

  it('puts the focus on the list once the bar is gone, and on the title without a list', async () => {
    vi.mocked(api.updateAccount).mockResolvedValue(ada);
    await open();
    tick('ada');
    const clear = within(await bar()).getByRole('button', { name: 'Clear' });
    clear.focus();
    fireEvent.click(clear);
    const all = () => screen.getByRole('checkbox', { name: 'Select all' });
    await waitFor(() => expect(all()).toHaveFocus());
    const approve = async (names: string[], left: AccountEntry[]) => {
      names.forEach(tick);
      const button = within(await bar()).getByRole('button', { name: 'Approve' });
      button.focus();
      fireEvent.click(button);
      lists(left);
      fireEvent.click(question().getByRole('button', { name: /^Approve access for/ }));
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    };
    await approve(['ada'], [bo, cy]);
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Ada' })).toBeNull());
    await waitFor(() => expect(all()).toHaveFocus());
    await approve(['bo', 'cy'], []);
    await waitFor(() => expect(screen.queryByRole('table')).toBeNull());
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveFocus());
  });

  it.each([1, 3])('names the one that failed of %i', async (count) => {
    vi.mocked(api.updateAccount)
      .mockRejectedValueOnce(new APIError('down', 'The service is down.', 503))
      .mockResolvedValue(bo);
    await open();
    ['ada', 'bo', 'cy'].slice(0, count).forEach(tick);
    await choose('Approve');
    fireEvent.click(question().getByRole('button', { name: /^Approve access for/ }));
    await waitFor(() => expect(api.updateAccount).toHaveBeenCalledTimes(count));
    const failed = await screen.findByRole('region', { name: 'Not done' });
    expect(within(failed).getAllByRole('listitem')).toHaveLength(1);
    expect(failed).toHaveTextContent('Ada ada@example.testThe service is down.');
    const done = question().queryByRole('region', { name: 'Approved' });
    if (count === 1) expect(done).toBeNull();
    else expect(within(done!).getAllByRole('listitem')).toHaveLength(2);
  });

  it('goes on past one that fails, and stops once access is refused', async () => {
    vi.mocked(api.updateAccount)
      .mockRejectedValueOnce(new APIError('down', 'The service is down.', 503))
      .mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'Could not connect.'))
      .mockResolvedValueOnce(cy)
      .mockImplementationOnce(async () => {
        // The list may not be read any more either.
        vi.mocked(api.listAccounts).mockRejectedValue(refused);
        throw refused;
      });
    const refused = new APIError('forbidden', 'Not an administrator.', 403);
    await open([ada, bo, cy, person('dee'), person('eli')]);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Approve');
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 5 people' }));
    await waitFor(() => expect(api.listAccounts).toHaveBeenCalledTimes(2));
    await act(async () => {});
    await screen.findByRole('dialog', { name: 'Approved 1 person' });
    expect(api.updateAccount).toHaveBeenCalledTimes(4);
    const items = within(question().getByRole('region', { name: 'Not done' })).getAllByRole(
      'listitem',
    );
    expect(items).toHaveLength(4);
    expect(items[0]).toHaveTextContent('The service is down.');
    // It may have been done all the same.
    expect(items[1]).toHaveTextContent('No answer. The list shows whether it was done.');
    expect(items[2]).toHaveTextContent('Not an administrator.');
    expect(items[3]).toHaveTextContent('Not tried.');
    expect(question().getByRole('region', { name: 'Approved' })).toHaveTextContent(
      'Cy cy@example.test',
    );
    expect(question().getByRole('alert')).toHaveTextContent('Administrator access was refused.');
    // Only then the page says it too.
    expect(screen.queryByText('Admin access required')).toBeNull();
    fireEvent.click(question().getAllByRole('button', { name: 'Close' }).at(-1)!);
    expect(await screen.findByText('Admin access required')).toBeInTheDocument();
  });

  it('holds the end of the session until its result is read', async () => {
    const ended = new APIError('unauthorized', 'Sign in first.', 401);
    const expire = async () => {
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
      throw ended;
    };
    const signOut = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, signOut);
    vi.mocked(api.updateAccount).mockResolvedValueOnce(ada).mockImplementation(expire);
    await open();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Approve');
    vi.mocked(api.listAccounts).mockImplementation(expire);
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 3 people' }));
    await screen.findByRole('dialog', { name: 'Approved 1 person' });
    await act(async () => {});
    expect(question().getByRole('alert')).toHaveTextContent('Your session ended.');
    expect(question().getByRole('region', { name: 'Approved' })).toHaveTextContent('Ada');
    expect(question().getByRole('region', { name: 'Not done' })).toHaveTextContent(/Not tried\.$/);
    expect(signOut).not.toHaveBeenCalled();
    fireEvent.click(question().getByRole('button', { name: 'Sign in' }));
    expect(signOut).toHaveBeenCalledOnce();
    window.removeEventListener(AUTH_EXPIRED_EVENT, signOut);
  });

  it('waits half a minute for an answer, and then can be closed', async () => {
    vi.mocked(api.updateAccount).mockImplementation(
      (_account, _action, _reason, signal) =>
        new Promise((_resolve, reject) => {
          signal?.addEventListener('abort', () =>
            reject(new DOMException('The request was aborted.', 'AbortError')),
          );
        }),
    );
    await open();
    tick('ada');
    tick('bo');
    await choose('Approve');
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 2 people' }));
    await act(() => vi.advanceTimersByTimeAsync(ANSWER_MS - 1));
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-busy', 'true');
    await act(() => vi.advanceTimersByTimeAsync(1));
    vi.useRealTimers();
    const failed = await screen.findByRole('region', { name: 'Not done' });
    const [first, second] = within(failed).getAllByRole('listitem');
    expect(first).toHaveTextContent('No answer. The list shows whether it was done.');
    // The next would wait as long.
    expect(second).toHaveTextContent('Not tried.');
    expect(api.updateAccount).toHaveBeenCalledTimes(1);
    fireEvent.click(question().getAllByRole('button', { name: 'Close' }).at(-1)!);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('stops after the request that is out once the page is left, and says how far it got', async () => {
    const said = vi.spyOn(toast, 'error').mockReturnValue('');
    const answer = deferred<AccountEntry>();
    vi.mocked(api.updateAccount)
      .mockResolvedValueOnce(ada)
      .mockRejectedValueOnce(new APIError('down', 'The service is down.', 503))
      .mockReturnValueOnce(answer.promise);
    const taken = {
      total: 5,
      accounts: [{ id: 'lead', label: 'lead@example.test', is_admin: true }],
    };
    await open([{ ...ada, same_name: taken }, bo, cy, person('dee'), person('eli')]);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all' }));
    await choose('Approve');
    const closing = () => {
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    expect(question().getAllByRole('link')).toHaveLength(2);
    expect(closing()).toBe(false);
    fireEvent.click(question().getByRole('button', { name: 'Approve access for 5 people' }));
    await waitFor(() => expect(api.updateAccount).toHaveBeenCalledTimes(3));
    // Nothing in the question leads away while it runs, and closing the tab asks first.
    expect(question().queryByRole('link')).toBeNull();
    expect(question().getByText('lead@example.test')).toBeInTheDocument();
    expect(closing()).toBe(true);
    cleanup();
    await act(async () => answer.resolve(cy));
    expect(api.updateAccount).toHaveBeenCalledTimes(3);
    expect(said).toHaveBeenCalledExactlyOnceWith('Approved 2 people · 1 failed · 2 not tried');
    expect(closing()).toBe(false);
    said.mockRestore();
  });
});
