// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/accounts';
import type { AccountEntry } from '@/lib/api/accounts';
import { APIError } from '@/lib/utils/errors';
import { chooseOption } from '@/components/ui/__tests__/select';
import { accountAdminEn } from '@/lib/i18n/dictionaries/accountAdmin';
import { COUNT_VIEWS, FILTERS, STATES } from './options';
import AccountsPage from './page';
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
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
const account: AccountEntry = {
  id: 'new-user',
  email: 'user@example.test',
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: {
    status: 'pending',
    purpose: 'Research project',
    review_reason: null,
    version: 4,
    submitted_at: '2026-10-28T00:00:00Z',
    reviewed_at: null,
  },
  created_at: '2026-10-28T00:00:00Z',
  running_turns: defaultRunningTurns,
};
beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, '', '/admin/users');
  window.localStorage.clear();
  vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [account], total: 1 });
  auth.refreshUser.mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});
/** Focus as the keyboard does: jsdom has no focus heuristics, so this says the focus shows. */
function focusByKeyboard(element: HTMLElement) {
  const matches = Element.prototype.matches;
  const visible = vi.spyOn(Element.prototype, 'matches').mockImplementation(function (
    this: Element,
    selector: string,
  ) {
    return selector === ':focus-visible' ? this === element : matches.call(this, selector);
  });
  act(() => element.focus());
  visible.mockRestore();
}
describe('independent account review', () => {
  it('shows application context and sends the exact account version on approval', async () => {
    vi.mocked(api.updateAccount).mockResolvedValue({
      ...account,
      waitlist: { ...account.waitlist, status: 'approved', version: 5 },
    });
    render(<AccountsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review user@example.test' }));
    expect(screen.getByText('Research project')).toBeInTheDocument();
    // A pending application opens on no action, with nothing ready to apply.
    const action = screen.getByRole('combobox', { name: 'Action' });
    expect(action).toHaveTextContent('Choose an action…');
    expect(screen.getByRole('button', { name: 'Choose an action first' })).toBeDisabled();
    chooseOption(action, 'Approve access');
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    await waitFor(() => expect(api.updateAccount).toHaveBeenCalledWith(account, 'approve', ''));
    expect(api.listAccounts).toHaveBeenCalledTimes(2);
    expect(auth.refreshUser).not.toHaveBeenCalled();
  });
  it('a conflict locks the stale action until the operator refreshes', async () => {
    vi.mocked(api.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    render(<AccountsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review user@example.test' }));
    chooseOption(screen.getByRole('combobox', { name: 'Action' }), 'Approve access');
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('changed while you were reviewing');
    expect(screen.getByRole('button', { name: 'Approve access' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    expect(api.updateAccount).toHaveBeenCalledTimes(1);
  });
  it('decline reason is explicitly identified as visible to the applicant', async () => {
    vi.mocked(api.updateAccount).mockResolvedValue(account);
    render(<AccountsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review user@example.test' }));
    fireEvent.click(screen.getByRole('combobox', { name: 'Action' }));
    fireEvent.click(screen.getByRole('option', { name: 'Decline application' }));
    fireEvent.change(screen.getByLabelText('Reason shown to the applicant (optional)'), {
      target: { value: 'Please add context' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Decline application' }));
    fireEvent.click(screen.getByRole('button', { name: 'Decline application' }));
    await waitFor(() =>
      expect(api.updateAccount).toHaveBeenCalledWith(account, 'reject', 'Please add context'),
    );
  });
  it('never offers approving an unverified account', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [{ ...account, email_verified: false }],
      total: 1,
    });
    render(<AccountsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Review user@example.test' }));
    fireEvent.click(screen.getByRole('combobox', { name: 'Action' }));
    expect(within(screen.getByRole('listbox')).queryByText('Approve access')).toBeNull();
  });
});
describe('the people table', () => {
  const lead: AccountEntry = {
    ...account,
    id: 'lead',
    email: 'lead@example.test',
    waitlist: { ...account.waitlist, status: 'approved', purpose: '' },
    teams: [
      { id: 'team-lab', name: 'Lab', role: 'owner' },
      { id: 'team-side', name: 'Side project', role: 'member' },
    ],
  };
  it('lists everyone by default with the teams each person is in', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [lead], total: 1 });
    render(<AccountsPage />);
    const lab = await screen.findByRole('link', { name: 'Lab (owner)' });
    expect(lab).toHaveAttribute('href', '/admin/users/teams/team-lab');
    expect(screen.getByRole('link', { name: 'Side project' })).toHaveAttribute(
      'href',
      '/admin/users/teams/team-side',
    );
    expect(api.listAccounts).toHaveBeenCalledWith('', 0, expect.any(AbortSignal), {
      accountStatus: '',
      q: '',
      sort: 'created',
      team: '',
    });
    expect(screen.getByRole('link', { name: 'People' })).toHaveAttribute('aria-current', 'page');
  });
  it('a count shows the accounts it counts and keeps the view in the address bar', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [account],
      total: 1,
      counts: { all: 3, 'admission:pending': 1, 'status:suspended': 2 },
    });
    render(<AccountsPage />);
    const counts = await screen.findByRole('group', { name: 'Account counts' });
    fireEvent.click(within(counts).getByRole('button', { name: /Waiting/ }));
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenLastCalledWith(
        'pending',
        0,
        expect.any(AbortSignal),
        expect.objectContaining({ accountStatus: '' }),
      ),
    );
    expect(window.location.search).toBe('?status=pending');
    expect(within(counts).getByRole('button', { name: /Waiting/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(within(counts).getByRole('button', { name: /Suspended/ }));
    await waitFor(() => expect(window.location.search).toBe('?state=suspended'));
    expect(api.listAccounts).toHaveBeenLastCalledWith(
      '',
      0,
      expect.any(AbortSignal),
      expect.objectContaining({ accountStatus: 'suspended' }),
    );
  });
  it('a Withdrawn view finds the active accounts whose access was withdrawn', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [account],
      total: 1,
      // Suspending or closing an account withdraws its access too; those
      // accounts have their own views, so Withdrawn counts the active ones.
      counts: {
        all: 4,
        'admission:revoked': 3,
        'admission:revoked,status:active': 1,
        'status:suspended': 1,
        'status:deleted': 1,
      },
    });
    render(<AccountsPage />);
    const counts = await screen.findByRole('group', { name: 'Account counts' });
    const withdrawn = within(counts).getByRole('button', { name: /Withdrawn/ });
    expect(withdrawn).toHaveTextContent(/^Withdrawn 1$/);
    // A closed account (stored as `deleted`) is counted as Closed.
    expect(within(counts).getByRole('button', { name: /Closed/ })).toHaveTextContent(/^Closed 1$/);
    fireEvent.click(withdrawn);
    await waitFor(() => expect(window.location.search).toBe('?status=revoked&state=active'));
    expect(api.listAccounts).toHaveBeenLastCalledWith(
      'revoked',
      0,
      expect.any(AbortSignal),
      expect.objectContaining({ accountStatus: 'active' }),
    );
    expect(withdrawn).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('combobox', { name: 'Application status' })).toHaveTextContent(
      'Access withdrawn',
    );
    expect(screen.getByRole('combobox', { name: 'Account state' })).toHaveTextContent('Active');
  });
  it('says when each account was last active, and what that counts on hover and focus', async () => {
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [
        {
          ...lead,
          last_login_at: '2026-12-11T12:00:00Z',
          last_active_at: '2026-12-19T12:00:00Z',
        },
        { ...account, last_login_at: null, last_active_at: null },
      ],
      total: 2,
    });
    render(<AccountsPage />);
    const header = await screen.findByRole('columnheader', { name: 'Last active' });
    // The keyboard reaches what the column counts, and a screen reader hears it.
    const hint = within(header).getByRole('button', { name: 'Last active' });
    expect(hint).toHaveAccessibleDescription(/^When this account last signed in/);
    expect(screen.queryByRole('tooltip')).toBeNull();
    focusByKeyboard(hint);
    expect(screen.getByRole('tooltip')).toHaveTextContent(/^When this account last signed in/);
    const columns = screen.getAllByRole('columnheader').map((cell) => cell.textContent);
    expect(columns.indexOf('Last active')).toBe(columns.indexOf('Last sign-in') + 1);
    const cells = (label: string) => {
      const row = screen.getByRole('button', { name: `Details for ${label}` }).closest('tr')!;
      return within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent);
    };
    const at = columns.indexOf('Last active');
    expect(cells('lead@example.test')[at]).toBe('12/19/2026');
    expect(cells('lead@example.test')[at - 1]).toBe('12/11/2026');
    expect(cells('user@example.test')[at]).toBe('Never');
  });
  it('opens a team link on its members and shows everyone again on request', async () => {
    window.history.replaceState(null, '', '/admin/users?team=team-lab&q=lead');
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [lead], total: 1 });
    render(<AccountsPage />);
    expect(await screen.findByText('Members of Lab')).toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: 'Search accounts' })).toHaveValue('lead');
    expect(api.listAccounts).toHaveBeenCalledWith('', 0, expect.any(AbortSignal), {
      accountStatus: '',
      q: 'lead',
      sort: 'created',
      team: 'team-lab',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Show everyone' }));
    await waitFor(() => expect(window.location.search).toBe('?q=lead'));
    expect(screen.queryByText('Members of Lab')).not.toBeInTheDocument();
  });
  it('opens an account under its row with what the row leaves out, and closes it again', async () => {
    const reviewed: AccountEntry = {
      ...lead,
      waitlist: { ...lead.waitlist, purpose: 'Compiler coursework' },
      reviewed_by: 'admin@example.test',
      identity: {
        locale: null,
        email: 'lead@example.test',
        email_verified: true,
        login_name: 'lead',
        phone: '+1 555 0100',
        has_password: true,
        identity_verified: true,
        user_name: 'Lead Person',
        label: 'lead@example.test',
      },
    };
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [reviewed], total: 1 });
    render(<AccountsPage />);
    const toggle = await screen.findByRole('button', { name: 'Details for lead@example.test' });
    expect(screen.getByText('Lead Person')).toBeInTheDocument();
    expect(screen.queryByText('Compiler coursework')).toBeNull();
    expect(screen.queryByText(/admin@example\.test/)).toBeNull();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('Compiler coursework')).toBeInTheDocument();
    expect(screen.getByText(/admin@example\.test/)).toBeInTheDocument();
    expect(screen.getByText('+1 555 0100')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Review lead@example.test' })).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Compiler coursework')).toBeNull();
  });
  it('offers other pages only when the view has them', async () => {
    render(<AccountsPage />);
    await screen.findByRole('button', { name: 'Review user@example.test' });
    expect(screen.queryByRole('button', { name: 'Next' })).toBeNull();
    cleanup();
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [account], total: 120 });
    render(<AccountsPage />);
    expect(await screen.findByText('1–50 of 120')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(api.listAccounts).toHaveBeenLastCalledWith(
        '',
        50,
        expect.any(AbortSignal),
        expect.objectContaining({ q: '' }),
      ),
    );
    expect(await screen.findByText('51–100 of 120')).toBeInTheDocument();
  });
  it('writes a search to the address bar once typing pauses', async () => {
    // The clock still runs, but the pause need not be waited out.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [account], total: 1 });
    render(<AccountsPage />);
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
  it('clears every filter, a search still settling included', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true });
    window.history.replaceState(null, '', '/admin/users?status=pending&team=team-lab&q=lead');
    render(<AccountsPage />);
    fireEvent.change(await screen.findByRole('searchbox', { name: 'Search accounts' }), {
      target: { value: 'leader' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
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
    // The search typed before the clear does not land after it.
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(window.location.search).toBe('');
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull();
  });
});

/** Every application status with every account state, as the address names them. */
const COMBINATIONS = FILTERS.flatMap((status) =>
  STATES.map((state) => [status.value, state.value] as const),
);
const statusName = (value: string) =>
  accountAdminEn[FILTERS.find((option) => option.value === value)!.label];
const stateName = (value: string) =>
  accountAdminEn[STATES.find((option) => option.value === value)!.label];

describe('filtering by application status and account state', () => {
  it.each([
    ['', ''],
    ['pending', ''],
    ['', 'suspended'],
    ['approved', 'suspended'],
    ['revoked', 'active'],
    ['not_applied', 'deleted'],
  ] as const)(
    'opens status "%s" with state "%s" from an address, on those accounts, as chosen',
    async (status, state) => {
      const query = new URLSearchParams({
        ...(status && { status }),
        ...(state && { state }),
      }).toString();
      window.history.replaceState(null, '', `/admin/users${query && `?${query}`}`);
      render(<AccountsPage />);
      await waitFor(() =>
        expect(api.listAccounts).toHaveBeenCalledWith(
          status,
          0,
          expect.any(AbortSignal),
          expect.objectContaining({ accountStatus: state }),
        ),
      );
      expect(window.location.search).toBe(query && `?${query}`);
      expect(screen.getByRole('combobox', { name: 'Application status' })).toHaveTextContent(
        statusName(status),
      );
      expect(screen.getByRole('combobox', { name: 'Account state' })).toHaveTextContent(
        stateName(state),
      );
      // A view is marked only when it is exactly what is applied.
      const view = COUNT_VIEWS.find((item) => item.status === status && item.state === state);
      const counts = screen.getByRole('group', { name: 'Account counts' });
      expect(
        within(counts)
          .queryAllByRole('button', { pressed: true })
          .map((button) => button.textContent?.trim()),
      ).toEqual(view ? [accountAdminEn[view.label as keyof typeof accountAdminEn]] : []);
    },
  );

  it('reaches every status with every state from its two controls, each leaving the other', async () => {
    render(<AccountsPage />);
    const status = await screen.findByRole('combobox', { name: 'Application status' });
    const state = screen.getByRole('combobox', { name: 'Account state' });
    for (const [chosenStatus, chosenState] of COMBINATIONS) {
      chooseOption(status, statusName(chosenStatus));
      chooseOption(state, stateName(chosenState));
      await waitFor(() =>
        expect(api.listAccounts).toHaveBeenLastCalledWith(
          chosenStatus,
          0,
          expect.any(AbortSignal),
          expect.objectContaining({ accountStatus: chosenState }),
        ),
      );
      expect(status).toHaveTextContent(statusName(chosenStatus));
      expect(state).toHaveTextContent(stateName(chosenState));
    }
  });

  it('keeps the account state in the row of views', async () => {
    render(<AccountsPage />);
    const counts = await screen.findByRole('group', { name: 'Account counts' });
    expect(counts.parentElement).toContainElement(
      screen.getByRole('combobox', { name: 'Account state' }),
    );
  });
});
describe('rows', () => {
  const named: AccountEntry = {
    ...account,
    id: 'named',
    email: 'named@example.test',
    waitlist: { ...account.waitlist, status: 'approved' },
    teams: [{ id: 'team-lab', name: 'Lab', role: 'member' }],
    identity: {
      locale: null,
      email: 'named@example.test',
      email_verified: true,
      login_name: null,
      phone: null,
      has_password: true,
      identity_verified: true,
      user_name: 'Named Person',
      label: 'named@example.test',
    },
  };
  beforeEach(() => {
    vi.mocked(api.listAccounts).mockResolvedValue({ accounts: [named], total: 1 });
  });
  it('keeps the chosen density in this browser, compact unless chosen', async () => {
    render(<AccountsPage />);
    const density = await screen.findByRole('group', { name: 'Density' });
    expect(within(density).getByRole('button', { name: 'Compact' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    // Compact rows hold one line: the name, with the address in full detail.
    await screen.findByText('Named Person');
    expect(screen.queryByText('named@example.test')).toBeNull();
    fireEvent.click(within(density).getByRole('button', { name: 'Comfortable' }));
    expect(screen.getByText('named@example.test')).toBeInTheDocument();
    expect(window.localStorage.getItem('agents.admin.users.density')).toBe('comfortable');
    cleanup();
    render(<AccountsPage />);
    expect(
      await within(await screen.findByRole('group', { name: 'Density' })).findByRole('button', {
        name: 'Comfortable',
      }),
    ).toHaveAttribute('aria-pressed', 'true');
    cleanup();
    window.localStorage.setItem('agents.admin.users.density', 'roomy');
    render(<AccountsPage />);
    expect(
      within(await screen.findByRole('group', { name: 'Density' })).getByRole('button', {
        name: 'Compact',
      }),
    ).toHaveAttribute('aria-pressed', 'true');
  });
  it('calls an account without a name Unnamed user, beside its email or else its id', async () => {
    const unnamed: AccountEntry = {
      ...named,
      id: 'unnamed',
      email: 'unnamed@example.test',
      identity: {
        ...named.identity!,
        email: 'unnamed@example.test',
        user_name: null,
        label: 'unnamed@example.test',
      },
    };
    // With no email, login name or phone, the server's label is the bare id.
    const bare: AccountEntry = {
      ...named,
      id: '01BAREACCOUNT',
      email: null,
      identity: { ...named.identity!, email: null, user_name: null, label: '01BAREACCOUNT' },
    };
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [named, unnamed, bare],
      total: 3,
    });
    render(<AccountsPage />);
    const row = (label: string) =>
      screen.getByRole('button', { name: `Details for ${label}` }).closest('tr')!;
    await screen.findByText('Named Person');
    const userCell = (label: string) => row(label).querySelector<HTMLElement>('th, td')!;
    // Compact rows hold one line, so the email or id follows on it.
    expect(userCell('unnamed@example.test')).toHaveTextContent(
      /^Unnamed user · unnamed@example\.test$/,
    );
    expect(userCell('Unnamed user (01BAREACCOUNT)')).toHaveTextContent(
      /^Unnamed user · 01BAREACCOUNT$/,
    );
    expect(userCell('named@example.test')).toHaveTextContent(/^Named Person$/);
    // Comfortable rows put it on the second line, as for a named account.
    fireEvent.click(screen.getByRole('button', { name: 'Comfortable' }));
    for (const [label, first, second] of [
      ['named@example.test', 'Named Person', 'named@example.test'],
      ['unnamed@example.test', 'Unnamed user', 'unnamed@example.test'],
      ['Unnamed user (01BAREACCOUNT)', 'Unnamed user', '01BAREACCOUNT'],
    ]) {
      const [name, detail] = userCell(label).querySelector('button + div')!.children;
      expect(name.textContent).toBe(first);
      expect(detail.textContent).toBe(second);
    }
    // The id, where it is all there is, reads as an id.
    expect(within(userCell('Unnamed user (01BAREACCOUNT)')).getByText('01BAREACCOUNT')).toHaveClass(
      'font-mono',
    );
  });
  it('opens from its chevron or a click on the row, but not from a link or a selection', async () => {
    render(<AccountsPage />);
    const chevron = await screen.findByRole('button', { name: 'Details for named@example.test' });
    expect(chevron).toHaveAttribute('aria-expanded', 'false');
    const row = chevron.closest('tr')!;
    const lab = screen.getByRole('link', { name: 'Lab' });
    lab.addEventListener('click', (event) => event.preventDefault());
    fireEvent.click(lab);
    expect(chevron).toHaveAttribute('aria-expanded', 'false');
    // The name opens the account's own page instead.
    const name = screen.getByRole('link', { name: 'Named Person' });
    expect(name).toHaveAttribute('href', '/admin/users/named');
    name.addEventListener('click', (event) => event.preventDefault());
    fireEvent.click(name);
    expect(chevron).toHaveAttribute('aria-expanded', 'false');
    const selection = vi.spyOn(window, 'getSelection').mockReturnValue({
      toString: () => 'Approved',
    } as Selection);
    fireEvent.click(within(row).getByText('Approved'));
    expect(chevron).toHaveAttribute('aria-expanded', 'false');
    selection.mockRestore();
    fireEvent.click(within(row).getByText('Approved'));
    expect(chevron).toHaveAttribute('aria-expanded', 'true');
    expect(chevron).toHaveAttribute('aria-controls', 'account-detail-named');
    expect(document.getElementById('account-detail-named')).toHaveTextContent('Lab');
    fireEvent.click(chevron);
    expect(chevron).toHaveAttribute('aria-expanded', 'false');
    expect(document.getElementById('account-detail-named')).toBeNull();
  });
  it("its name opens the account's page with the view it was opened from", async () => {
    window.history.replaceState(null, '', '/admin/users?status=revoked&state=active&q=named');
    vi.mocked(api.listAccounts).mockResolvedValue({
      accounts: [named],
      total: 1,
      counts: { all: 1, 'admission:revoked,status:active': 1 },
    });
    render(<AccountsPage />);
    const name = await screen.findByRole('link', { name: 'Named Person' });
    expect(name).toHaveAttribute(
      'href',
      '/admin/users/named?from=status%3Drevoked%26state%3Dactive%26q%3Dnamed',
    );
    // The view on screen, as it changes.
    const counts = screen.getByRole('group', { name: 'Account counts' });
    fireEvent.click(within(counts).getByRole('button', { name: /All/ }));
    await waitFor(() => expect(window.location.search).toBe('?q=named'));
    expect(await screen.findByRole('link', { name: 'Named Person' })).toHaveAttribute(
      'href',
      '/admin/users/named?from=q%3Dnamed',
    );
  });
  it('offers the account tools by what they do', async () => {
    render(<AccountsPage />);
    const tools = await screen.findByRole('button', { name: 'Account tools' });
    fireEvent.click(tools);
    const menu = screen.getByRole('menu', { name: 'Account tools' });
    expect(within(menu).getByRole('menuitem', { name: /Sign-up rules/ })).toHaveAttribute(
      'href',
      '/admin/users/policy',
    );
    expect(within(menu).getByRole('menuitem', { name: /Email announcements/ })).toHaveAttribute(
      'href',
      '/admin/users/mail',
    );
  });
});
