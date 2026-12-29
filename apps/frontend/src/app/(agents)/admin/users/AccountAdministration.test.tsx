// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as accounts from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import type { AccountEntry } from '@/lib/api/accounts';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { setBrowserLocale } from '@/test/browserLocale';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { openAbout } from '../aboutTestFixtures';
import { ActionEditor, actionsFor } from './AccountActions';
import { AccountNotes, SignInHistory } from './AccountDetails';
import AccountPolicyPage from './policy/page';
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
  it('erases a closed account only with its id typed and reports retained archives', async () => {
    vi.mocked(admin.eraseAccount).mockResolvedValue({
      account: { ...base, status: 'deleted', erased_at: 'now' },
      deleted: { agent_jobs: 3, agent_threads: 1 },
      retained_archives: ['sandbox-archives/x'],
      retained_snapshots: [],
      left_on_removed_hosts: [
        {
          host: 'gpu-3',
          sandboxes: [{ id: 'asbx_1', container_name: 'chat-1', generation: 1 }],
          environment_runs: [],
        },
      ],
    });
    const done = vi.fn();
    render(
      <ActionEditor account={{ ...base, status: 'deleted' }} onDone={done} onCancel={vi.fn()} />,
    );
    const erase = screen.getByRole('button', { name: 'Erase account' });
    expect(erase).toBeDisabled();
    expect(erase).toHaveClass('ui-button-danger');
    // The id to type is shown, to copy, and the data is said to be gone for good.
    expect(screen.getByText(base.id)).toBeInTheDocument();
    expect(screen.getByText('The erased data cannot be recovered.')).toBeInTheDocument();
    const typed = screen.getByLabelText('Type the account id to confirm');
    fireEvent.change(typed, { target: { value: base.id.slice(0, -1) } });
    expect(erase).toBeDisabled();
    fireEvent.submit(typed);
    expect(admin.eraseAccount).not.toHaveBeenCalled();
    fireEvent.change(typed, { target: { value: base.id } });
    fireEvent.click(erase);
    expect(await screen.findByText(/Erased 4 rows/)).toHaveTextContent('1 sandbox archive');
    expect(
      screen.getByText(
        /The removed server gpu-3 may still hold files.* Sandboxes: asbx_1 \(chat-1\)\./,
      ),
    ).toBeInTheDocument();
    expect(admin.eraseAccount).toHaveBeenCalledWith(base.id, base.id);
    expect(done).toHaveBeenCalled();
  });
  it('hands a shared team to a member, and lists the obstruction erasure reports', async () => {
    const team = {
      id: 'team-lab',
      name: 'Lab',
      revision: 2,
      members: [{ user_id: 'member-1', role: 'admin', label: 'member@example.edu' }],
      ineligible_members: 0,
    };
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({ teams: [team] });
    vi.mocked(admin.transferOwnedTeam).mockResolvedValue({ teams: [] });
    vi.mocked(admin.eraseAccount).mockRejectedValue(
      new Error('The account owns teams other members still use: Lab (team-lab).'),
    );
    render(
      <ActionEditor account={{ ...base, status: 'deleted' }} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
    expect(await screen.findByText('Teams it owns')).toBeInTheDocument();
    // No member is chosen for the administrator, and nothing is handed over until one is.
    const owner = screen.getByRole('combobox', { name: 'New owner' });
    expect(owner).toHaveTextContent('Choose a member…');
    expect(screen.getByRole('button', { name: 'Hand over' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Type the account id to confirm'), {
      target: { value: base.id },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Erase account' }));
    expect(await screen.findByText(/other members still use: Lab/)).toBeInTheDocument();
    chooseOption(owner, 'member@example.edu (team admin)');
    fireEvent.click(screen.getByRole('button', { name: 'Hand Lab to member@example.edu' }));
    await waitFor(() =>
      expect(admin.transferOwnedTeam).toHaveBeenCalledWith(base.id, 'team-lab', 'member-1'),
    );
    await waitFor(() => expect(screen.queryByText('Teams it owns')).not.toBeInTheDocument());
  });
  it('offers a member with no sign-in label as Unnamed user, with the id that tells them apart', async () => {
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({
      teams: [
        {
          id: 'team-lab',
          name: 'Lab',
          revision: 2,
          members: [
            { user_id: '01MEMBERONE', role: 'admin', label: null },
            { user_id: '01MEMBERTWO', role: 'member', label: null },
          ],
          ineligible_members: 0,
        },
      ],
    });
    render(
      <ActionEditor account={{ ...base, status: 'deleted' }} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
    const owner = await screen.findByRole('combobox', { name: 'New owner' });
    expect(optionNames(owner)).toEqual([
      'Unnamed user (01MEMBERONE) (team admin)',
      'Unnamed user (01MEMBERTWO)',
    ]);
    chooseOption(owner, 'Unnamed user (01MEMBERTWO)');
    expectReady(screen.getByRole('button', { name: 'Hand Lab to Unnamed user (01MEMBERTWO)' }));
  });
  it('says how many members cannot take a team, and never that it has no other member', async () => {
    const member = { user_id: 'member-1', role: 'member', label: 'member@example.edu' };
    vi.mocked(admin.listOwnedTeams).mockResolvedValue({
      teams: [
        { id: 'team-a', name: 'A', revision: 1, members: [], ineligible_members: 1 },
        { id: 'team-b', name: 'B', revision: 1, members: [member], ineligible_members: 2 },
      ],
    });
    render(
      <ActionEditor account={{ ...base, status: 'deleted' }} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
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
  it('reports teams deleted and environments kept by an erasure', async () => {
    vi.mocked(admin.eraseAccount).mockResolvedValue({
      account: { ...base, status: 'deleted', erased_at: 'now' },
      deleted: { agent_jobs: 1 },
      retained_archives: [],
      retained_snapshots: [],
      deleted_teams: ['team-alone'],
      handed_environments: ['env-1', 'env-2'],
    });
    render(
      <ActionEditor account={{ ...base, status: 'deleted' }} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
    fireEvent.change(screen.getByLabelText('Type the account id to confirm'), {
      target: { value: base.id },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Erase account' }));
    const result = await screen.findByText(/Erased 1 row of Agent data\./);
    expect(result).toHaveTextContent('1 team it owned alone was deleted.');
    expect(result).toHaveTextContent('2 team environments it made stay with their teams.');
  });
  it.each([
    ['an approved account', base],
    ['a pending application', { ...base, waitlist: { ...base.waitlist, status: 'pending' } }],
    ['a suspended account', { ...base, status: 'suspended' }],
    ['a closed account', { ...base, status: 'deleted' }],
  ] as const)('chooses no action for %s until the administrator picks one', (_, account) => {
    render(<ActionEditor account={account} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByRole('combobox', { name: 'Action' })).toHaveTextContent('Choose an action…');
    // The button is held until an action is chosen, and then says what it does.
    expect(screen.getByRole('button', { name: 'Choose an action first' })).toBeDisabled();
    for (const name of [
      'Withdraw access',
      'Approve access',
      'Decline application',
      'Restore account',
    ])
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
    expect(accounts.updateAccount).not.toHaveBeenCalled();
  });
  it('approves an application only once Approve access is chosen', async () => {
    const pending = { ...base, waitlist: { ...base.waitlist, status: 'pending' as const } };
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    render(<ActionEditor account={pending} onDone={vi.fn()} onCancel={vi.fn()} />);
    chooseOption(screen.getByRole('combobox', { name: 'Action' }), 'Approve access');
    const approve = screen.getByRole('button', { name: 'Approve access' });
    // Approving gives access: the normal button, applied at once.
    expect(approve).toHaveClass('ui-button-primary');
    fireEvent.click(approve);
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledWith(pending, 'approve', ''),
    );
  });
  it('sends the version that was read, and a conflict locks the action until it is read again', async () => {
    const pending = { ...base, waitlist: { ...base.waitlist, status: 'pending' as const } };
    vi.mocked(accounts.updateAccount).mockRejectedValue(
      new APIError('version_conflict', 'Changed', 409),
    );
    render(<ActionEditor account={pending} onDone={vi.fn()} onCancel={vi.fn()} />);
    const action = screen.getByRole('combobox', { name: 'Action' });
    // It opens on no action, with nothing ready to apply.
    expect(action).toHaveTextContent('Choose an action…');
    expect(screen.getByRole('button', { name: 'Choose an action first' })).toBeDisabled();
    chooseOption(action, 'Approve access');
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('changed while you were reviewing');
    expect(screen.getByRole('button', { name: 'Approve access' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Approve access' }));
    expect(accounts.updateAccount).toHaveBeenCalledTimes(1);
    expect(accounts.updateAccount).toHaveBeenCalledWith(pending, 'approve', '');
  });
  it('says that the applicant sees the reason of a refusal', async () => {
    const pending = { ...base, waitlist: { ...base.waitlist, status: 'pending' as const } };
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    render(<ActionEditor account={pending} onDone={vi.fn()} onCancel={vi.fn()} />);
    chooseOption(screen.getByRole('combobox', { name: 'Action' }), 'Decline application');
    fireEvent.change(screen.getByLabelText('Reason shown to the applicant (optional)'), {
      target: { value: 'Please add context' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Decline application' }));
    fireEvent.click(screen.getByRole('button', { name: 'Decline application' }));
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledWith(pending, 'reject', 'Please add context'),
    );
  });
  it('never offers approving an unverified account', () => {
    const pending = { ...base, waitlist: { ...base.waitlist, status: 'pending' as const } };
    expect(actionsFor(pending)).toContain('approve');
    expect(actionsFor({ ...pending, email_verified: false })).not.toContain('approve');
  });
  it('gives a step that takes something away the red button, named by its verb', () => {
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    for (const name of ['Withdraw access', 'Suspend account', 'Close account']) {
      chooseOption(screen.getByRole('combobox', { name: 'Action' }), name);
      expect(screen.getByRole('button', { name })).toHaveClass('ui-button-danger');
    }
  });
  it('asks once more before withdrawing access, and goes back on request (#1718)', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    const done = vi.fn();
    render(<ActionEditor account={base} onDone={done} onCancel={vi.fn()} />);
    fireEvent.click(screen.getByRole('combobox', { name: 'Action' }));
    fireEvent.click(screen.getByRole('option', { name: 'Withdraw access' }));
    fireEvent.click(screen.getByRole('button', { name: 'Withdraw access' }));
    expect(accounts.updateAccount).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Go back' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Withdraw access' }));
    await waitFor(() => expectReady(screen.getByRole('button', { name: 'Withdraw access' })));
    fireEvent.click(screen.getByRole('button', { name: 'Withdraw access' }));
    await waitFor(() => expect(accounts.updateAccount).toHaveBeenCalledWith(base, 'revoke', ''));
    expect(done).toHaveBeenCalled();
  });
  it('explains that the administrator list undoes withdrawing a listed account', () => {
    render(
      <ActionEditor account={{ ...base, is_admin: true }} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole('combobox', { name: 'Action' }));
    fireEvent.click(screen.getByRole('option', { name: 'Remove administrator' }));
    expect(
      screen.getByText(/Refused while its email is in Administrator email addresses/),
    ).toBeVisible();
  });
  it('follows the administrator’s language (review F11)', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    try {
      render(
        <LocaleProvider>
          <ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />
        </LocaleProvider>,
      );
      fireEvent.click(await screen.findByRole('combobox', { name: '操作' }));
      fireEvent.click(screen.getByRole('option', { name: '撤销权限' }));
      expect(screen.getByRole('button', { name: '撤销权限' })).toBeInTheDocument();
      expect(screen.getByText(/停止该账号的 Agent 工作/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '关闭' })).toBeInTheDocument();
    } finally {
      window.localStorage.clear();
    }
  });
  it('closes at the version the administrator read', async () => {
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    render(
      <ActionEditor
        account={{ ...base, status: 'suspended' }}
        onDone={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('combobox', { name: 'Action' }));
    fireEvent.click(screen.getByRole('option', { name: 'Close account' }));
    fireEvent.click(screen.getByRole('button', { name: 'Close account' }));
    expect(accounts.updateAccount).not.toHaveBeenCalled();
    expect(screen.getByRole('alertdialog')).toHaveTextContent(
      'Close account for user@example.edu? This applies at once.',
    );
    // Held until what it reaches has been counted: a click before then does nothing.
    expect(screen.getByRole('button', { name: 'Close account' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Close account' }));
    expect(accounts.updateAccount).not.toHaveBeenCalled();
    await waitFor(() => expectReady(screen.getByRole('button', { name: 'Close account' })));
    fireEvent.click(screen.getByRole('button', { name: 'Close account' }));
    await waitFor(() =>
      expect(accounts.updateAccount).toHaveBeenCalledWith(
        { ...base, status: 'suspended' },
        'delete',
        '',
      ),
    );
  });
  it('saves the private note and the suspension message', async () => {
    vi.mocked(admin.saveAccountNotes).mockResolvedValue(base);
    const saved = vi.fn();
    render(<AccountNotes account={base} onSaved={saved} />);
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
    const { rerender } = render(<AccountNotes account={base} onSaved={vi.fn()} />);
    const newer = at(8, { admin_note: 'From a colleague' });
    rerender(<AccountNotes account={newer} onSaved={vi.fn()} />);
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
    const { rerender } = render(<AccountNotes account={base} onSaved={vi.fn()} />);
    fireEvent.change(note(), { target: { value: 'Mine' } });
    // Another change of the account leaves the notes as they were edited from.
    const approved = at(8);
    rerender(<AccountNotes account={approved} onSaved={vi.fn()} />);
    rerender(<AccountNotes account={at(9, { admin_note: 'Theirs' })} onSaved={vi.fn()} />);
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
    render(<AccountNotes account={base} onSaved={saved} />);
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
      await screen.findByText(/ · Password · Refused \(wrong password\) · 192\.0\.2\.1$/),
    ).toBeVisible();
    expect(screen.getByText(/ · Phone code · Signed in · 192\.0\.2\.2$/)).toBeVisible();
    expect(screen.getByText(/ · passkey · Refused \(device_lost\) · 192\.0\.2\.3$/)).toBeVisible();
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
      const english = await screen.findByText(
        /^Dec 10, 2026, .+ · Phone code · Signed in · 192\.0\.2\.2$/,
      );
      expect(english).toBeVisible();
      expect(english).toHaveAttribute(
        'title',
        expect.stringMatching(/\nDec 10, 2026, 12:00:00\sPM UTC$/),
      );

      fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
      const chinese = screen.getByText(
        /^2026年12月10日 .+ · 手机验证码 · 登录成功 · 192\.0\.2\.2$/,
      );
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
  it('purges sign-in records older than a number of days', async () => {
    vi.mocked(admin.listSignupDomains).mockResolvedValue({
      domains: [],
      approval_policy: 'manual',
    });
    vi.mocked(admin.purgeLoginEvents).mockResolvedValue({ deleted: 12 });
    render(<AccountPolicyPage />);
    fireEvent.change(screen.getByLabelText('Older than (days)'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Purge' }));
    // Irreversible, so asked once more with its scope (review F6), and the
    // number of days typed out again before the red button enables.
    expect(screen.getByText(/older than 30 days\? This cannot be undone/)).toBeInTheDocument();
    expect(screen.getByText('Deleted sign-in records cannot be recovered.')).toBeInTheDocument();
    const remove = screen.getByRole('button', { name: 'Delete the records older than 30 days' });
    expect(remove).toHaveClass('ui-button-danger');
    expect(remove).toBeDisabled();
    const typed = screen.getByLabelText('Type the number of days to confirm');
    expect(typed).toHaveFocus();
    fireEvent.change(typed, { target: { value: '3' } });
    expect(remove).toBeDisabled();
    fireEvent.click(remove);
    expect(admin.purgeLoginEvents).not.toHaveBeenCalled();
    fireEvent.change(typed, { target: { value: '30' } });
    expectReady(remove);
    fireEvent.click(remove);
    expect(await screen.findByText('Deleted 12 sign-in records.')).toBeInTheDocument();
    expect(admin.purgeLoginEvents).toHaveBeenCalledWith({ olderThanDays: 30 });
  });
  it('asks for the number of days before it offers to purge', () => {
    vi.mocked(admin.listSignupDomains).mockResolvedValue({
      domains: [],
      approval_policy: 'manual',
    });
    render(<AccountPolicyPage />);
    const days = screen.getByLabelText('Older than (days)');
    fireEvent.change(days, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Purge' }));
    // The browser says the field is empty; no "older than  days?" to confirm.
    expect(days).toBeInvalid();
    expect(screen.queryByText(/This cannot be undone/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Delete the records/ })).not.toBeInTheDocument();
    expect(admin.purgeLoginEvents).not.toHaveBeenCalled();
  });
});
