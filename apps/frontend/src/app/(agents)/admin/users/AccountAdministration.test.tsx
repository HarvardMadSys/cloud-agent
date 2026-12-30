// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as accounts from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import type { AccountAction, AccountEntry } from '@/lib/api/accounts';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { setBrowserLocale } from '@/test/browserLocale';
import { deferred } from '@/test/deferred';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { openAbout } from '../aboutTestFixtures';
import { AccessActions } from './AccessActions';
import { ask, heard, offered } from './accessTestFixtures';
import { AccountNotes, SignInHistory } from './AccountDetails';
import { actionsFor, whyFewer } from './decisions';
import { ErasureSummary } from './Erasure';
import { OwnedTeams } from './OwnedTeams';
import AccountPolicyPage from './policy/page';
import { useUnsaved } from './unsaved';
import { defaultRunningTurns } from '@/test/accounts';

const auth = vi.hoisted(() => ({ state: { user: { id: 'admin' } } }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => auth,
  useSignedInAccount: () => auth.state.user.id,
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accounts', () => ({ updateAccount: vi.fn(), listAccounts: vi.fn() }));
vi.mock('@/lib/api/accountAdmin', () => ({
  eraseAccount: vi.fn(),
  saveAccountNotes: vi.fn(),
  listLoginEvents: vi.fn(),
  purgeLoginEvents: vi.fn(),
  listSignupDomains: vi.fn(),
  addSignupDomain: vi.fn(),
  removeSignupDomain: vi.fn(),
  listOwnedTeams: vi.fn(),
  transferOwnedTeam: vi.fn(),
  getAccountImpact: vi.fn(),
}));

const NO_IMPACT: admin.AccountImpact = {
  running_turns: 0,
  queued_turns: 0,
  waiting_messages: 0,
  active_goals: 0,
  live_sandboxes: 0,
  resident_chats: 0,
  environment_runs: 0,
  environment_actions: 0,
  sessions: 0,
  teams_alone: 0,
  teams_shared: 0,
  sandboxes: 0,
  unsettled_environment_runs: 0,
  retained_archives: 0,
  retained_snapshots: 0,
  hosts_to_clear: [],
  left_on_removed_hosts: [],
  team_environments: 0,
  termination_open: false,
};

const base: AccountEntry = {
  id: '01ARZ3NDEKTSV4RRFFQ69G5FAV',
  email: 'user@example.edu',
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: {
    status: 'approved',
    purpose: '',
    review_reason: null,
    version: 7,
    submitted_at: null,
    reviewed_at: null,
  },
  created_at: '2026-10-29T00:00:00Z',
  running_turns: defaultRunningTurns,
};
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(admin.listOwnedTeams).mockResolvedValue({ teams: [] });
  vi.mocked(admin.getAccountImpact).mockResolvedValue(NO_IMPACT);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('account decisions', () => {
  it('offers closing live accounts and reopening closed ones, nothing once erased', () => {
    expect(actionsFor(base)).toEqual(['revoke', 'grant_admin', 'suspend', 'delete']);
    expect(actionsFor({ ...base, status: 'suspended' })).toEqual(['restore', 'delete']);
    expect(actionsFor({ ...base, status: 'deleted' })).toEqual(['resume']);
    expect(actionsFor({ ...base, status: 'deleted', erased_at: '2026-10-29T01:00:00Z' })).toEqual(
      [],
    );
    const login = {
      ...base,
      email: null,
      email_verified: false,
      waitlist: { ...base.waitlist, status: 'pending' as const },
      identity: {
        locale: null,
        email: null,
        email_verified: false,
        login_name: 'ops',
        phone: null,
        has_password: true,
        identity_verified: true,
        user_name: null,
        label: 'ops',
      },
    };
    // A login-name account is verified by its identity, not by an email.
    expect(actionsFor(login)[0]).toBe('approve');
  });
  const pending = { ...base, waitlist: { ...base.waitlist, status: 'pending' as const } };
  const closed = { ...base, status: 'deleted' as const };
  const cancel = () => screen.getByRole('button', { name: 'Cancel' });
  /** The button of the question that applies `action`. */
  const apply = (action: string) =>
    within(screen.getByRole('dialog')).getByRole('button', { name: action });

  it('never offers approving an unverified account', () => {
    expect(actionsFor(pending)).toContain('approve');
    expect(actionsFor({ ...pending, email_verified: false })).not.toContain('approve');
    render(<AccessActions account={{ ...pending, email_verified: false }} {...heard()} />);
    expect(screen.getByRole('button', { name: 'Decline' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve access' })).toBeNull();
  });

  it('has Decline and Approve access beside a small menu while an application waits', () => {
    render(<AccessActions account={pending} {...heard()} />);
    expect(screen.getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Decline',
      'Approve access',
      '',
    ]);
    expect(screen.getByRole('button', { name: 'Approve access' })).toHaveClass('ui-button-primary');
    expect(offered()).toEqual(['Suspend account', 'Close account']);
  });

  it.each([
    [
      'an approved account',
      base,
      ['Withdraw access', 'Grant administrator', 'Suspend account', 'Close account'],
    ],
    [
      'an administrator',
      { ...base, is_admin: true },
      ['Withdraw access', 'Remove administrator', 'Suspend account', 'Close account'],
    ],
    [
      'an account whose access was withdrawn',
      { ...base, waitlist: { ...base.waitlist, status: 'revoked' } },
      ['Approve access', 'Suspend account', 'Close account'],
    ],
    ['a suspended account', { ...base, status: 'suspended' }, ['Restore account', 'Close account']],
    ['a closed account', closed, ['Reopen account', 'Erase permanently']],
  ] as const)(
    'has the actions for %s in one menu, and does none without asking',
    (_, account, names) => {
      render(<AccessActions account={account} {...heard()} />);
      expect(screen.getAllByRole('button')).toHaveLength(1);
      expect(offered()).toEqual(names);
      for (const name of names) {
        fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
        const dialog = ask(name);
        // Whom it is for, and Cancel under the first Enter.
        expect(dialog).toHaveTextContent('user@example.edu');
        expect(cancel()).toHaveFocus();
        fireEvent.click(cancel());
        offered();
      }
      expect(accounts.updateAccount).not.toHaveBeenCalled();
      expect(admin.eraseAccount).not.toHaveBeenCalled();
    },
  );

  it('offers nothing for an erased account', () => {
    const { container } = render(
      <AccessActions account={{ ...closed, erased_at: '2026-10-29T01:00:00Z' }} {...heard()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('approves the application that was asked about, also when another version is read meanwhile', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    const said = vi.spyOn(toast, 'success').mockReturnValue('');
    const events = heard();
    const { rerender } = render(<AccessActions account={pending} {...events} />);
    ask('Approve access');
    const other = { ...pending, waitlist: { ...pending.waitlist, version: 8, purpose: 'Other' } };
    rerender(<AccessActions account={other} {...events} />);
    fireEvent.click(apply('Approve access'));
    await waitFor(() => expect(events.onDone).toHaveBeenCalledOnce());
    expect(accounts.updateAccount).toHaveBeenCalledExactlyOnceWith(
      pending,
      'approve',
      '',
      expect.any(AbortSignal),
    );
    // The page may show somebody else by then.
    expect(said).toHaveBeenCalledWith('Approved user@example.edu');
    expect(screen.queryByRole('dialog')).toBeNull();
    said.mockRestore();
  });

  it('is locked by a conflict until it is closed, and has the account read again', async () => {
    vi.mocked(accounts.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    const events = heard();
    render(<AccessActions account={pending} {...events} />);
    ask('Approve access');
    fireEvent.click(apply('Approve access'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/^Somebody changed this account/);
    expect(events.onChanged).toHaveBeenCalledOnce();
    expect(apply('Approve access')).toBeDisabled();
    fireEvent.click(apply('Approve access'));
    expect(accounts.updateAccount).toHaveBeenCalledTimes(1);
    expect(events.onDone).not.toHaveBeenCalled();
  });

  it('shows why it was refused, and can be tried again', async () => {
    vi.mocked(accounts.updateAccount)
      .mockRejectedValueOnce(new APIError('last_admin', 'This is the last administrator.', 409))
      .mockResolvedValue(base);
    const events = heard();
    render(<AccessActions account={{ ...base, is_admin: true }} {...events} />);
    ask('Remove administrator');
    fireEvent.click(apply('Remove administrator'));
    expect(await screen.findByRole('alert')).toHaveTextContent('This is the last administrator.');
    expect(events.onChanged).not.toHaveBeenCalled();
    fireEvent.click(apply('Remove administrator'));
    await waitFor(() => expect(events.onDone).toHaveBeenCalledOnce());
  });

  it('says that the applicant sees the reason of a refusal, and that they can reapply', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    render(<AccessActions account={pending} {...heard()} />);
    const dialog = ask('Decline application');
    expect(dialog).toHaveTextContent('Declines the application; the user can reapply.');
    fireEvent.change(screen.getByLabelText('Reason shown to the applicant (optional)'), {
      target: { value: 'Please add context' },
    });
    fireEvent.click(apply('Decline application'));
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledWith(
        pending,
        'reject',
        'Please add context',
        expect.any(AbortSignal),
      ),
    );
  });

  it('gives a step that takes something away the red button, and what gives, the normal one', () => {
    render(<AccessActions account={{ ...base, is_admin: true }} {...heard()} />);
    for (const name of [
      'Withdraw access',
      'Remove administrator',
      'Suspend account',
      'Close account',
    ]) {
      ask(name);
      expect(apply(name)).toHaveClass('ui-button-danger');
      fireEvent.click(cancel());
    }
    cleanup();
    render(<AccessActions account={base} {...heard()} />);
    ask('Grant administrator');
    expect(apply('Grant administrator')).toHaveClass('ui-button-primary');
  });

  const OWN = 'adminAccounts.fewer.own';
  const LISTED = 'adminAccounts.fewer.listed';
  it.each<[string, Partial<AccountEntry>, boolean, AccountAction[], string | null]>([
    ['one’s own account', { is_admin: true }, true, [], OWN],
    ['one’s own, and listed', { is_admin: true, admin_by_setting: true }, true, [], OWN],
    [
      'a listed administrator',
      { is_admin: true, admin_by_setting: true },
      false,
      ['suspend', 'delete'],
      LISTED,
    ],
    [
      'a listed applicant',
      { waitlist: pending.waitlist, admin_by_setting: true },
      false,
      ['approve', 'suspend', 'delete'],
      LISTED,
    ],
    // Nothing that gives an account back is refused.
    [
      'a listed account, closed',
      { status: 'deleted', admin_by_setting: true },
      false,
      ['resume'],
      null,
    ],
    [
      'any other administrator',
      { is_admin: true, admin_by_setting: false },
      false,
      ['revoke', 'revoke_admin', 'suspend', 'delete'],
      null,
    ],
  ])(
    'offers for %s what the service takes, and has the reason for the rest',
    (_, changes, own, actions, why) => {
      const account: AccountEntry = { ...base, ...changes };
      expect(actionsFor(account, own)).toEqual(actions);
      expect(whyFewer(account, own)).toBe(why);
    },
  );

  it('follows the administrator’s language (review F11)', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    try {
      render(
        <LocaleProvider>
          <AccessActions account={base} {...heard()} />
        </LocaleProvider>,
      );
      fireEvent.click(await screen.findByRole('button', { name: '更改权限' }));
      fireEvent.click(screen.getByRole('menuitem', { name: '撤销权限' }));
      const dialog = screen.getByRole('dialog', { name: '撤销权限' });
      expect(dialog).toHaveTextContent(/停止该账号的 Agent 工作/);
      expect(within(dialog).getByRole('button', { name: '取消' })).toBeInTheDocument();
    } finally {
      window.localStorage.clear();
    }
  });

  it('closes at the version the administrator read, once what it reaches is counted', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    const suspended = { ...base, status: 'suspended' as const };
    render(<AccessActions account={suspended} {...heard()} />);
    ask('Close account');
    // A click before then does nothing.
    fireEvent.click(apply('Close account'));
    expect(accounts.updateAccount).not.toHaveBeenCalled();
    await waitFor(() => expectReady(apply('Close account')));
    fireEvent.click(apply('Close account'));
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledExactlyOnceWith(
        suspended,
        'delete',
        '',
        expect.any(AbortSignal),
      ),
    );
  });

  it('erases a closed account only with its id typed', async () => {
    const result = { deleted: {}, retained_archives: [] } as unknown as admin.ErasureResult;
    vi.mocked(admin.eraseAccount)
      .mockRejectedValueOnce(
        new Error('The account owns teams other members still use: Lab (team-lab).'),
      )
      .mockResolvedValue(result);
    const events = heard();
    render(<AccessActions account={closed} {...events} />);
    const dialog = ask('Erase permanently');
    const erase = apply('Erase account');
    expect(erase).toBeDisabled();
    expect(erase).toHaveClass('ui-button-danger');
    // The id to type is shown, to copy, and the data is said to be gone for good.
    expect(within(dialog).getByText(base.id)).toBeInTheDocument();
    expect(dialog).toHaveTextContent('The erased data cannot be recovered.');
    const typed = screen.getByLabelText('Type the account id to confirm');
    fireEvent.change(typed, { target: { value: base.id.slice(0, -1) } });
    expect(erase).toBeDisabled();
    fireEvent.submit(typed);
    expect(admin.eraseAccount).not.toHaveBeenCalled();
    fireEvent.change(typed, { target: { value: base.id } });
    fireEvent.click(erase);
    // A refusal says why, and what it names is read and counted again.
    expect(await screen.findByText(/other members still use: Lab/)).toBeInTheDocument();
    expect(events.onChanged).toHaveBeenCalledOnce();
    await waitFor(() => expect(admin.getAccountImpact).toHaveBeenCalledTimes(2));
    fireEvent.click(erase);
    await waitFor(() => expect(events.onErased).toHaveBeenCalledWith(result));
    expect(admin.eraseAccount).toHaveBeenLastCalledWith(base.id, base.id, expect.any(AbortSignal));
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});

describe('what an erasure left', () => {
  const result = {
    account: { ...base, status: 'deleted' as const, erased_at: 'now' },
    deleted: { agent_jobs: 1 },
    retained_archives: [],
    retained_snapshots: [],
  };
  it('names the archives, and what removed servers may still hold', () => {
    render(
      <ErasureSummary
        result={{
          ...result,
          deleted: { agent_jobs: 3, agent_threads: 1 },
          retained_archives: ['sandbox-archives/x'],
          left_on_removed_hosts: [
            {
              host: 'gpu-3',
              sandboxes: [{ id: 'asbx_1', container_name: 'chat-1', generation: 1 }],
              environment_runs: [],
            },
          ],
        }}
      />,
    );
    expect(screen.getByText(/Erased 4 rows/)).toHaveTextContent('1 sandbox archive');
    expect(
      screen.getByText(
        /The removed server gpu-3 may still hold files.* Sandboxes: asbx_1 \(chat-1\)\./,
      ),
    ).toBeInTheDocument();
  });
  it('counts the teams deleted and the environments kept', () => {
    render(
      <ErasureSummary
        result={{
          ...result,
          deleted_teams: ['team-alone'],
          handed_environments: ['env-1', 'env-2'],
        }}
      />,
    );
    const text = screen.getByText(/Erased 1 row of Agent data\./);
    expect(text).toHaveTextContent('1 team it owned alone was deleted.');
    expect(text).toHaveTextContent('2 team environments it made stay with their teams.');
  });
});

describe('the teams a closed account owns', () => {
  const lab = {
    id: 'team-lab',
    name: 'Lab',
    revision: 2,
    members: [{ user_id: 'member-1', role: 'admin', label: 'member@example.edu' }],
    ineligible_members: 0,
  };
  const teams = () => render(<OwnedTeams accountId={base.id} reload={0} />);

  it('are handed to a member that the administrator picks', async () => {
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({ teams: [lab] });
    vi.mocked(admin.transferOwnedTeam).mockResolvedValue({ teams: [] });
    teams();
    expect(await screen.findByRole('region', { name: 'Teams it owns' })).toBeInTheDocument();
    // No member is chosen for the administrator, and nothing is handed over until one is.
    const owner = screen.getByRole('combobox', { name: 'New owner' });
    expect(owner).toHaveTextContent('Choose a member…');
    expect(screen.getByRole('button', { name: 'Hand over' })).toBeDisabled();
    chooseOption(owner, 'member@example.edu (team admin)');
    fireEvent.click(screen.getByRole('button', { name: 'Hand Lab to member@example.edu' }));
    await waitFor(() =>
      expect(admin.transferOwnedTeam).toHaveBeenCalledWith(base.id, 'team-lab', 'member-1'),
    );
    await waitFor(() => expect(screen.queryByText('Teams it owns')).not.toBeInTheDocument());
  });

  it('offer a member with no sign-in label as Unnamed user, with the id that tells them apart', async () => {
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({
      teams: [
        {
          ...lab,
          members: [
            { user_id: '01MEMBERONE', role: 'admin', label: null },
            { user_id: '01MEMBERTWO', role: 'member', label: null },
          ],
        },
      ],
    });
    teams();
    const owner = await screen.findByRole('combobox', { name: 'New owner' });
    expect(optionNames(owner)).toEqual([
      'Unnamed user (01MEMBERONE) (team admin)',
      'Unnamed user (01MEMBERTWO)',
    ]);
    chooseOption(owner, 'Unnamed user (01MEMBERTWO)');
    expectReady(screen.getByRole('button', { name: 'Hand Lab to Unnamed user (01MEMBERTWO)' }));
  });

  it('say how many members cannot take a team, and never that it has no other member', async () => {
    const member = { user_id: 'member-1', role: 'member', label: 'member@example.edu' };
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({
      teams: [
        { id: 'team-a', name: 'A', revision: 1, members: [], ineligible_members: 1 },
        { id: 'team-b', name: 'B', revision: 1, members: [member], ineligible_members: 2 },
      ],
    });
    teams();
    expect(
      await screen.findByText(
        '1 other member cannot take the team: the account is closed, suspended or not approved.',
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        '2 other members cannot take the team: their accounts are closed, suspended or not approved.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/No other member/)).not.toBeInTheDocument();
    // Only the team with a member who can take it offers one.
    expect(optionNames(screen.getByRole('combobox', { name: 'New owner' }))).toEqual([
      'member@example.edu',
    ]);
  });
});

describe('the notes on an account', () => {
  it('saves the private note and the suspension message', async () => {
    vi.mocked(admin.saveAccountNotes).mockResolvedValue(base);
    const saved = vi.fn();
    render(<AccountNotes tellUnsaved={vi.fn()} account={base} onSaved={saved} />);
    fireEvent.change(screen.getByLabelText(/Administrator note/), { target: { value: 'VIP' } });
    fireEvent.change(screen.getByLabelText(/suspended account signs in/), {
      target: { value: 'Contact the lab' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save notes' }));
    await waitFor(() =>
      expect(admin.saveAccountNotes).toHaveBeenCalledWith(base, {
        admin_note: 'VIP',
        suspension_message: 'Contact the lab',
      }),
    );
    expect(saved).toHaveBeenCalled();
  });

  const at = (version: number, over: Partial<AccountEntry> = {}): AccountEntry => ({
    ...base,
    ...over,
    waitlist: { ...base.waitlist, version },
  });
  const note = () => screen.getByLabelText(/Administrator note/);
  const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save notes' }));

  it('takes in notes written elsewhere while none is being edited', async () => {
    vi.mocked(admin.saveAccountNotes).mockResolvedValue(base);
    const { rerender } = render(
      <AccountNotes tellUnsaved={vi.fn()} account={base} onSaved={vi.fn()} />,
    );
    const newer = at(8, { admin_note: 'From a colleague' });
    rerender(<AccountNotes tellUnsaved={vi.fn()} account={newer} onSaved={vi.fn()} />);
    expect(note()).toHaveValue('From a colleague');
    save();
    await waitFor(() =>
      expect(admin.saveAccountNotes).toHaveBeenCalledWith(newer, {
        admin_note: 'From a colleague',
        suspension_message: '',
      }),
    );
  });

  it('keeps an edit, and saves it against the notes it was made from', async () => {
    vi.mocked(admin.saveAccountNotes).mockResolvedValue(base);
    const { rerender } = render(
      <AccountNotes tellUnsaved={vi.fn()} account={base} onSaved={vi.fn()} />,
    );
    fireEvent.change(note(), { target: { value: 'Mine' } });
    // Another change of the account leaves the notes as they were edited from.
    const approved = at(8);
    rerender(<AccountNotes tellUnsaved={vi.fn()} account={approved} onSaved={vi.fn()} />);
    rerender(
      <AccountNotes
        tellUnsaved={vi.fn()}
        account={at(9, { admin_note: 'Theirs' })}
        onSaved={vi.fn()}
      />,
    );
    expect(note()).toHaveValue('Mine');
    save();
    // The server refuses it: the account is at version 9.
    await waitFor(() =>
      expect(admin.saveAccountNotes).toHaveBeenCalledWith(approved, {
        admin_note: 'Mine',
        suspension_message: '',
      }),
    );
  });

  it('saves a second time against what the first save answered', async () => {
    const first = at(8, { admin_note: 'One' });
    vi.mocked(admin.saveAccountNotes).mockResolvedValue(first);
    const saved = vi.fn();
    render(<AccountNotes tellUnsaved={vi.fn()} account={base} onSaved={saved} />);
    fireEvent.change(note(), { target: { value: 'One' } });
    save();
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    fireEvent.change(note(), { target: { value: 'Two' } });
    save();
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(2));
    expect(admin.saveAccountNotes).toHaveBeenLastCalledWith(first, {
      admin_note: 'Two',
      suspension_message: '',
    });
  });

  it('has nothing unsaved once notes that end in a blank line are saved', async () => {
    // The server trims both.
    const trimmed = at(8, { admin_note: 'One', suspension_message: 'Two' });
    vi.mocked(admin.saveAccountNotes).mockResolvedValue(trimmed);
    const { result } = renderHook(() => useUnsaved());
    const saved = vi.fn();
    render(<AccountNotes tellUnsaved={result.current.tell} account={base} onSaved={saved} />);
    fireEvent.change(note(), { target: { value: 'One\n' } });
    fireEvent.change(screen.getByLabelText(/suspended account signs in/), {
      target: { value: 'Two ' },
    });
    expect(result.current.parts).toEqual(['adminAccounts.heading.notes']);
    save();
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(result.current.parts).toEqual([]);
  });

  it('keeps what is typed during a save, as unsaved', async () => {
    const answer = deferred<AccountEntry>();
    vi.mocked(admin.saveAccountNotes).mockReturnValue(answer.promise);
    const { result } = renderHook(() => useUnsaved());
    const notes = (account: AccountEntry) => (
      <AccountNotes tellUnsaved={result.current.tell} account={account} onSaved={vi.fn()} />
    );
    const { rerender } = render(notes(base));
    fireEvent.change(note(), { target: { value: 'One ' } });
    save();
    fireEvent.change(note(), { target: { value: 'One more' } });
    const first = at(8, { admin_note: 'One' });
    await act(async () => answer.resolve(first));
    rerender(notes(first));
    expect(note()).toHaveValue('One more');
    expect(result.current.parts).toEqual(['adminAccounts.heading.notes']);
  });
});

describe('sign-in history', () => {
  const attempt = (method: string, failure_reason: string | null, ip: string) => ({
    method,
    outcome: failure_reason ? ('failure' as const) : ('success' as const),
    failure_reason,
    ip,
    user_agent: null,
    created_at: '2026-10-29T00:00:00Z',
  });
  const events = [
    attempt('password', 'invalid_password', '192.0.2.1'),
    attempt('phone', null, '192.0.2.2'),
    attempt('passkey', 'device_lost', '192.0.2.3'),
  ];

  it('names each attempt in words, and a code it does not know as recorded', async () => {
    vi.mocked(admin.listLoginEvents).mockResolvedValue({ events });
    render(<SignInHistory account={base} />);
    fireEvent.click(screen.getByRole('button', { name: 'Show sign-in history' }));
    expect(
      await screen.findByText('Refused (wrong password) · Password · 192.0.2.1'),
    ).toBeVisible();
    expect(screen.getByText('Signed in · Phone code · 192.0.2.2')).toBeVisible();
    expect(screen.getByText('Refused (device_lost) · passkey · 192.0.2.3')).toBeVisible();
  });

  it('purges the account’s records only once how it signs in is typed out', async () => {
    vi.mocked(admin.listLoginEvents).mockResolvedValue({ events });
    vi.mocked(admin.purgeLoginEvents).mockResolvedValue({ deleted: 3 });
    render(<SignInHistory account={base} />);
    fireEvent.click(screen.getByRole('button', { name: 'Show sign-in history' }));
    const purge = await screen.findByRole('button', { name: 'Purge this account’s history' });
    fireEvent.click(purge);
    fireEvent.click(screen.getByRole('button', { name: 'Keep them' }));
    expect(screen.queryByLabelText('Type the text below to confirm')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Purge this account’s history' }));
    // The red button names whose records it deletes, and waits for the phrase.
    const remove = screen.getByRole('button', {
      name: 'Delete the sign-in records of user@example.edu',
    });
    expect(remove).toHaveClass('ui-button-danger');
    expect(remove).toBeDisabled();
    const typed = screen.getByLabelText('Type the text below to confirm');
    fireEvent.change(typed, { target: { value: 'user@example' } });
    fireEvent.click(remove);
    expect(admin.purgeLoginEvents).not.toHaveBeenCalled();
    fireEvent.change(typed, { target: { value: 'user@example.edu' } });
    fireEvent.click(remove);
    await waitFor(() =>
      expect(admin.purgeLoginEvents).toHaveBeenCalledWith({ accountId: base.id }),
    );
    expect(await screen.findByText('No sign-in attempts recorded.')).toBeInTheDocument();
  });

  it('purges while the records are read again, and shows none that were read before', async () => {
    vi.mocked(admin.listLoginEvents).mockResolvedValueOnce({ events });
    vi.mocked(admin.purgeLoginEvents).mockResolvedValue({ deleted: 3 });
    render(<SignInHistory account={base} />);
    const show = screen.getByRole('button', { name: 'Show sign-in history' });
    fireEvent.click(show);
    fireEvent.click(await screen.findByRole('button', { name: 'Purge this account’s history' }));
    fireEvent.change(screen.getByLabelText('Type the text below to confirm'), {
      target: { value: 'user@example.edu' },
    });
    const reading = held<{ events: typeof events }>();
    vi.mocked(admin.listLoginEvents).mockReturnValueOnce(reading.promise);
    press(show);
    expectWaiting(show, admin.listLoginEvents, 2);
    const remove = screen.getByRole('button', {
      name: 'Delete the sign-in records of user@example.edu',
    });
    expectReady(remove);
    fireEvent.click(remove);
    expect(await screen.findByText('No sign-in attempts recorded.')).toBeInTheDocument();
    await reading.answer({ events });
    expect(screen.getByText('No sign-in attempts recorded.')).toBeInTheDocument();
    expectReady(show);
  });

  it('says when each attempt was made in the administrator’s language, not the browser’s', async () => {
    // Noon UTC is the same calendar day in every time zone the tests may run in.
    const noon = { ...attempt('phone', null, '192.0.2.2'), created_at: '2026-12-10T12:00:00Z' };
    // Chinese loads on demand, and this test reads it synchronously.
    await loadDictionary('zh-CN');
    setBrowserLocale('zh-CN');
    try {
      vi.mocked(admin.listLoginEvents).mockResolvedValue({ events: [noon] });
      render(
        <LocaleProvider>
          <LanguageMenu />
          <SignInHistory account={base} />
        </LocaleProvider>,
      );
      fireEvent.click(screen.getByRole('button', { name: 'Show sign-in history' }));
      // The local time, its zone named, and UTC on hover.
      expect(await screen.findByText('Signed in · Phone code · 192.0.2.2')).toBeVisible();
      const english = screen.getByText(/^Dec 10, 2026, .+$/);
      expect(english).toBeVisible();
      expect(english).toHaveAttribute(
        'title',
        expect.stringMatching(/\nDec 10, 2026, 12:00:00\sPM UTC$/),
      );

      fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
      expect(screen.getByText('登录成功 · 手机验证码 · 192.0.2.2')).toBeVisible();
      const chinese = screen.getByText(/^2026年12月10日 .+$/);
      expect(chinese).toBeVisible();
      expect(chinese).toHaveAttribute(
        'title',
        expect.stringMatching(/\n2026年12月10日 UTC 12:00:00$/),
      );
    } finally {
      vi.restoreAllMocks();
      window.localStorage.clear();
    }
  });
});

describe('sign-up policy', () => {
  it('says that an empty list approves everyone, explains the list and adds a wildcard', async () => {
    vi.mocked(admin.listSignupDomains).mockResolvedValue({
      domains: [],
      approval_policy: 'domains',
    });
    vi.mocked(admin.addSignupDomain).mockResolvedValue({
      domains: [{ domain: 'lab.edu', is_wildcard: true, created_at: 'now', created_by: 'admin' }],
      approval_policy: 'domains',
    });
    render(<AccountPolicyPage />);
    const empty = 'This list is empty, so every verified account is approved automatically.';
    expect(await screen.findByText(empty)).toBeInTheDocument();
    expect(openAbout('Signup domain allowlist')).toHaveTextContent(
      'Verified accounts from these domains are approved automatically; others wait for review.',
    );
    fireEvent.change(screen.getByLabelText('Domain to add'), { target: { value: '*.lab.edu' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add domain' }));
    expect(await screen.findByText('*.lab.edu')).toBeInTheDocument();
    expect(screen.queryByText(empty)).not.toBeInTheDocument();
    expect(admin.addSignupDomain).toHaveBeenCalledWith('*.lab.edu');
  });
});
