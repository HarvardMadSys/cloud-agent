// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as accounts from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import type { MailPreview } from '@/lib/api/accountAdmin';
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
import { MailComposer } from './mail/MailComposer';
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
  previewMail: vi.fn(),
  testMail: vi.fn(),
  createMail: vi.fn(),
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

describe('mail to accounts', () => {
  it('sends only after a preview, to the chosen states', async () => {
    vi.mocked(admin.previewMail).mockResolvedValue({
      recipient_count: 4,
      subject: 'Upgrade',
      html: '<p>Hi</p>',
      text: 'Hi',
    });
    vi.mocked(admin.createMail).mockResolvedValue({ recipient_count: 4 } as never);
    const sent = vi.fn();
    render(<MailComposer onSent={sent} />);
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'Upgrade' } });
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: '**Hi**' } });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Waiting for review' }));
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/4 recipients/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    // Sending is confirmed with the count the preview showed.
    expect(screen.getByText('Send this message to 4 accounts now?')).toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Send to 4 accounts' }));
    await waitFor(() =>
      expect(admin.createMail).toHaveBeenCalledWith(
        {
          template_key: null,
          template_vars: {},
          subject: 'Upgrade',
          body_markdown: '**Hi**',
          target_statuses: ['active'],
          target_admissions: ['approved', 'pending'],
        },
        null,
      ),
    );
    expect(await screen.findByText('Queued for 4 accounts.')).toBeInTheDocument();
    expect(sent).toHaveBeenCalled();
  });
  /**
   * A message previewed for two accounts, to go at `when`; returns the Send at
   * field. `switchable` renders it in a language the account menu changes in
   * place, as the admin pages do.
   */
  async function previewScheduled(when: string, { switchable = false } = {}) {
    vi.mocked(admin.previewMail).mockResolvedValue({
      recipient_count: 2,
      subject: 'S',
      html: '<p>x</p>',
      text: 'x',
    });
    const composer = <MailComposer onSent={vi.fn()} />;
    render(
      switchable ? (
        <LocaleProvider>
          <LanguageMenu />
          {composer}
        </LocaleProvider>
      ) : (
        composer
      ),
    );
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'S' } });
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: 'x' } });
    const field = screen.getByLabelText('Send at (leave empty to send now)');
    fireEvent.change(field, { target: { value: when } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/2 recipients/)).toBeInTheDocument();
    return field;
  }
  it('checks Send at again at Confirm, as the server measures it then', async () => {
    // 50 s into 10:00, the current minute can still be scheduled.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 11, 1, 10, 0, 50));
    await previewScheduled('2026-12-01T10:00');
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/Schedule this message to 2 accounts for/)).toBeInTheDocument();
    // Confirmed at 10:01:05, it is more than the server's minute of grace past.
    vi.setSystemTime(new Date(2026, 11, 1, 10, 1, 5));
    fireEvent.click(screen.getByRole('button', { name: 'Schedule for 2 accounts' }));
    expect(screen.getByText(/That time has passed/)).toBeInTheDocument();
    expect(screen.queryByText(/Schedule this message/)).not.toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
  });
  it('says a time the server finds past as it says one of its own', async () => {
    // This browser's clock may be behind the server's: the server has the last word.
    vi.mocked(admin.createMail).mockRejectedValue(
      new APIError(
        'scheduled_in_past',
        'Choose a time in the future, or leave Send at empty to send now.',
        422,
      ),
    );
    await previewScheduled('2999-01-01T10:00');
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    fireEvent.click(screen.getByRole('button', { name: 'Schedule for 2 accounts' }));
    expect(await screen.findByText(/That time has passed/)).toBeInTheDocument();
    expect(screen.queryByText(/Schedule this message/)).not.toBeInTheDocument();
    expect(admin.createMail).toHaveBeenCalledOnce();
  });
  it('asks again once Send at changes, and says a time already past instead of asking to schedule it', async () => {
    const when = await previewScheduled('2999-01-01T10:00');
    // The picker offers nothing before the current minute.
    const earliest = new Date(when.getAttribute('min') ?? '').getTime();
    expect(Math.abs(earliest - Date.now())).toBeLessThan(2 * 60_000);
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/Schedule this message to 2 accounts for/)).toBeInTheDocument();
    // A time picked while the confirmation is open is not the one it asked about.
    fireEvent.change(when, { target: { value: '2020-01-01T10:00' } });
    expect(screen.queryByText(/Schedule this message/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/That time has passed/)).toBeInTheDocument();
    expect(screen.queryByText(/Schedule this message/)).not.toBeInTheDocument();
    // Choosing another time answers it, and a time still to come is confirmed as before.
    fireEvent.change(when, { target: { value: '2999-01-01T11:00' } });
    expect(screen.queryByText(/That time has passed/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/Schedule this message to 2 accounts for/)).toBeInTheDocument();
    expect(screen.queryByText(/That time has passed/)).not.toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
  });
  it('says a time later than the server can store instead of asking to schedule it', async () => {
    // West of UTC, this is in the year 10000 there: it would be sent as
    // `+010000-…Z`, which the server cannot read.
    const when = await previewScheduled('9999-12-31T23:00');
    // The picker offers nothing later than a day before the end of the year
    // 9999, which is still in that year in UTC from any time zone.
    expect(when).toHaveAttribute('max', '9999-12-30T00:00');
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/later than the server can store/)).toBeInTheDocument();
    expect(screen.queryByText(/Schedule this message/)).not.toBeInTheDocument();
    // Choosing another time answers it. A year past 9999, which a picker may
    // take and `Date` cannot read, is refused too.
    fireEvent.change(when, { target: { value: '10000-01-01T00:00' } });
    expect(screen.queryByText(/later than the server can store/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/later than the server can store/)).toBeInTheDocument();
    expect(screen.queryByText(/Schedule this message/)).not.toBeInTheDocument();
    // The latest time offered is confirmed as before.
    fireEvent.change(when, { target: { value: '9999-12-30T00:00' } });
    expect(screen.queryByText(/later than the server can store/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/Schedule this message to 2 accounts for/)).toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
  });
  /** A request still on its way, and the function that answers it. */
  function onItsWay<T>() {
    let answer!: (value: T) => void;
    const request = new Promise<T>((resolve) => {
      answer = resolve;
    });
    return { request, answer };
  }
  it('holds Send at while the message is being scheduled, at the time it was sent with', async () => {
    const { request, answer } = onItsWay<never>();
    vi.mocked(admin.createMail).mockReturnValue(request);
    const when = await previewScheduled('2999-01-01T10:00');
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    fireEvent.click(screen.getByRole('button', { name: 'Schedule for 2 accounts' }));
    expect(admin.createMail).toHaveBeenCalledOnce();
    // A time changed now would close the confirmation as if cancelled, and the
    // answer for the old time would then stand under the new one.
    expect(when).toBeDisabled();
    // So would an edit to the message or its audience, which was not what was sent.
    expect(screen.getByLabelText('Subject')).toBeDisabled();
    expect(screen.getByLabelText('Body (Markdown)')).toBeDisabled();
    for (const box of screen.getAllByRole('checkbox')) expect(box).toBeDisabled();
    expect(screen.getByText(/Schedule this message to 2 accounts for/)).toBeInTheDocument();
    answer({ recipient_count: 2 } as never);
    expect(await screen.findByText('Queued for 2 accounts.')).toBeInTheDocument();
    expect(when).toBeEnabled();
    expect(screen.getByLabelText('Subject')).toBeEnabled();
    expect(when).toHaveValue('2999-01-01T10:00');
  });
  it('holds Send at while a test is on its way', async () => {
    const { request, answer } = onItsWay<{ ok: boolean }>();
    vi.mocked(admin.testMail).mockReturnValue(request);
    const when = await previewScheduled('2999-01-01T10:00');
    fireEvent.click(screen.getByRole('button', { name: 'Send me a test' }));
    expect(when).toBeDisabled();
    answer({ ok: true });
    expect(await screen.findByText(/A test was sent/)).toBeInTheDocument();
    expect(when).toBeEnabled();
  });
  it('leaves the message open while a preview is on its way, which an edit then makes stale', async () => {
    const { request, answer } = onItsWay<MailPreview>();
    vi.mocked(admin.previewMail).mockReturnValue(request);
    render(<MailComposer onSent={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'S' } });
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: 'x' } });
    press(screen.getByRole('button', { name: 'Preview' }));
    // A preview sends nothing, so nothing is held but the actions.
    expectWaiting(screen.getByRole('button', { name: 'Preview' }), admin.previewMail);
    expect(screen.getByLabelText('Subject')).toBeEnabled();
    expect(screen.getByLabelText('Body (Markdown)')).toBeEnabled();
    expect(screen.getByLabelText('Send at (leave empty to send now)')).toBeEnabled();
    for (const box of screen.getAllByRole('checkbox')) expect(box).toBeEnabled();
    // An edit made meanwhile is not what the preview shows, so it asks for another.
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: 'y' } });
    answer({ recipient_count: 2, subject: 'S', html: '<p>x</p>', text: 'x' });
    expect(await screen.findByText(/changed since the preview/)).toBeInTheDocument();
    expect(screen.queryByText(/2 recipients/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  });
  it('asks for a new preview once the message or its audience changes (review R2)', async () => {
    vi.mocked(admin.previewMail).mockResolvedValue({
      recipient_count: 4,
      subject: 'S',
      html: '<p>x</p>',
      text: 'x',
    });
    render(<MailComposer onSent={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'S' } });
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/4 recipients/)).toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Send' }));
    // Widen the audience and rewrite the body after the preview.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Waiting for review' }));
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), {
      target: { value: 'unreviewed text' },
    });
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    expect(screen.getByText(/changed since the preview/)).toBeInTheDocument();
    expect(screen.queryByText(/4 recipients/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledTimes(2));
    expect(vi.mocked(admin.previewMail).mock.calls[1][0]).toMatchObject({
      body_markdown: 'unreviewed text',
      target_admissions: ['approved', 'pending'],
    });
    expectReady(await screen.findByRole('button', { name: 'Send' }));
    expect(admin.createMail).not.toHaveBeenCalled();
  });
  it('says at preview that the deployment cannot send mail, and offers no send or test', async () => {
    vi.mocked(admin.previewMail).mockResolvedValue({
      recipient_count: 2,
      subject: 'S',
      html: '<p>x</p>',
      text: 'x',
      delivery_problem: 'Account mail is not configured, so this message cannot be sent.',
    });
    render(<MailComposer onSent={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'S' } });
    fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: 'x' } });
    expectReady(screen.getByRole('button', { name: 'Send me a test' }));
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    // The preview still shows the message and its audience, and why it cannot go.
    expect(await screen.findByText(/2 recipients/)).toBeInTheDocument();
    expect(screen.getByText(/Account mail is not configured/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Send me a test' })).toBeDisabled();
    expect(admin.createMail).not.toHaveBeenCalled();
  });
  it('offers no closed accounts as an audience', () => {
    render(<MailComposer onSent={vi.fn()} />);
    expect(screen.getByRole('checkbox', { name: 'Active' })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Closed' })).not.toBeInTheDocument();
  });
  it('labels a template’s fields in words', () => {
    render(<MailComposer onSent={vi.fn()} />);
    chooseOption(screen.getByLabelText('Message'), 'Scheduled maintenance');
    expect(screen.getByLabelText('Date')).toHaveAttribute('placeholder', 'Date');
    expect(screen.getByLabelText('Duration')).toHaveAttribute('placeholder', 'Duration');
    chooseOption(screen.getByLabelText('Message'), 'Announcement');
    expect(screen.getByLabelText('Feature name')).toHaveAttribute('placeholder', 'Feature name');
    expect(screen.getByLabelText('Description')).toHaveAttribute('placeholder', 'Description');
  });
  describe('through a change of language', () => {
    // The language menu stores the choice, which the next test would open in.
    afterEach(() => localStorage.clear());
    it('names the audience by the states the account list shows, in the new language too', async () => {
      render(
        <LocaleProvider>
          <LanguageMenu />
          <MailComposer onSent={vi.fn()} />
        </LocaleProvider>,
      );
      const boxes = () =>
        screen.getAllByRole('checkbox').map((box) => box.closest('label')?.textContent);
      expect(boxes()).toEqual([
        'Active',
        'Suspended',
        'Approved',
        'Waiting for review',
        'Not applied',
        'Declined',
        'Access withdrawn',
      ]);
      fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
      await waitFor(() =>
        expect(boxes()).toEqual([
          '正常',
          '已停用',
          '已批准',
          '等待审核',
          '未申请',
          '已拒绝',
          '已撤销权限',
        ]),
      );
    });
    it.each([
      [
        '2020-01-01T10:00',
        /That time has passed/,
        '这个时间已经过去。请选择将来的时间，或把发送时间留空以立即发送。',
      ],
    ])(
      'says why Send at %s is refused in the new language, until it changes',
      async (time, said, zh) => {
        const when = await previewScheduled(time, { switchable: true });
        fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
        expect(screen.getByText(said)).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
        expect(await screen.findByText(zh)).toBeInTheDocument();
        expect(screen.queryByText(said)).not.toBeInTheDocument();
        // Choosing another time answers it, whatever language it was said in.
        fireEvent.change(when, { target: { value: '2999-01-01T10:00' } });
        expect(screen.queryByText(zh)).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: '定时发送' }));
        expect(screen.getByText(/把这封邮件发给 2 个账号？/)).toBeInTheDocument();
        expect(admin.createMail).not.toHaveBeenCalled();
      },
    );
    it('says a notice already on screen again in the new language', async () => {
      vi.mocked(admin.createMail).mockResolvedValue({ recipient_count: 2 } as never);
      await previewScheduled('2999-01-01T10:00', { switchable: true });
      fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
      fireEvent.click(screen.getByRole('button', { name: 'Schedule for 2 accounts' }));
      expect(await screen.findByText('Queued for 2 accounts.')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
      expect(await screen.findByText('已排队，将发给 2 个账号。')).toBeInTheDocument();
    });
  });
});
