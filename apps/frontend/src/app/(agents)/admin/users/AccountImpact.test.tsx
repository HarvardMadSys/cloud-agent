// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import * as accounts from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import type { AccountEntry } from '@/lib/api/accounts';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary, translate, type TranslationKey } from '@/lib/i18n/translate';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';
import { expectReady } from '@/test/heldRequest';
import { ActionEditor } from './AccountActions';
import { impactLines, RECOUNT_MS, stillStopping } from './AccountImpact';
import { STATES, stateLabel } from './options';
import { defaultRunningTurns } from '@/test/accounts';

vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
  useSignedInAccount: () => undefined,
}));
vi.mock('@/lib/api/accounts', () => ({ updateAccount: vi.fn() }));
vi.mock('@/lib/api/accountAdmin', () => ({
  eraseAccount: vi.fn(),
  listOwnedTeams: vi.fn(),
  transferOwnedTeam: vi.fn(),
  getAccountImpact: vi.fn(),
}));

const NOTHING: admin.AccountImpact = {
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
/** An account at work: two turns running, one sandbox live, signed in on three browsers. */
const BUSY: admin.AccountImpact = {
  ...NOTHING,
  running_turns: 2,
  queued_turns: 1,
  waiting_messages: 4,
  active_goals: 1,
  live_sandboxes: 1,
  resident_chats: 1,
  environment_runs: 1,
  environment_actions: 2,
  sessions: 3,
  teams_alone: 1,
  teams_shared: 2,
  sandboxes: 1,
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
const closed: AccountEntry = { ...base, status: 'deleted' };

const en = (key: TranslationKey, vars?: Record<string, string | number>) =>
  translate('en', key, vars);
const zh = (key: TranslationKey, vars?: Record<string, string | number>) =>
  translate('zh-CN', key, vars);

/** Choose `action` and press its button once, which opens the confirmation. */
function confirmStep(action: string): HTMLElement {
  chooseOption(screen.getByRole('combobox', { name: 'Action' }), action);
  fireEvent.click(screen.getByRole('button', { name: action }));
  return screen.getByRole('alertdialog');
}

function renderInChinese(account: AccountEntry) {
  window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  return render(
    <LocaleProvider>
      <ActionEditor account={account} onDone={vi.fn()} onCancel={vi.fn()} />
    </LocaleProvider>,
  );
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(admin.listOwnedTeams).mockResolvedValue({ teams: [] });
  vi.mocked(admin.getAccountImpact).mockResolvedValue(NOTHING);
});
afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.useRealTimers();
});

describe('the soft delete is called Close account', () => {
  it('in the action menu, the state and the counts, in English and Chinese', () => {
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    const names = optionNames(screen.getByRole('combobox', { name: 'Action' }));
    expect(names).toContain('Close account');
    expect(names).not.toContain('Delete account');
    cleanup();
    render(<ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />);
    expect(optionNames(screen.getByRole('combobox', { name: 'Action' }))).toEqual([
      'Reopen account',
    ]);
    expect(stateLabel(STATES, 'deleted', en)).toBe('Closed');
    expect(stateLabel(STATES, 'deleted', zh)).toBe('已关闭');
    expect(en('adminAccounts.count.deleted')).toBe('Closed');
    expect(zh('adminAccounts.count.deleted')).toBe('已关闭');
    expect(zh('adminAccounts.action.delete')).toBe('关闭账号');
    expect(zh('adminAccounts.action.resume')).toBe('重新开启账号');
  });
  it('explains that closing keeps the data and that a reopened account needs a new approval', () => {
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    chooseOption(screen.getByRole('combobox', { name: 'Action' }), 'Close account');
    expect(
      screen.getByText(/Its data is kept, and once reopened it needs a new approval/),
    ).toBeVisible();
  });
});

describe('the confirmation of an action that ends access', () => {
  it('counts what suspending stops, and holds Confirm until it is counted', async () => {
    const counted = deferred<admin.AccountImpact>();
    vi.mocked(admin.getAccountImpact).mockReturnValue(counted.promise);
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    const dialog = confirmStep('Suspend account');
    expect(within(dialog).getByRole('status')).toHaveTextContent('Counting what this affects…');
    expect(within(dialog).getByRole('button', { name: 'Suspend account' })).toBeDisabled();
    expect(admin.getAccountImpact).toHaveBeenCalledWith(base.id, expect.any(AbortSignal));
    counted.resolve(BUSY);
    const list = await within(dialog).findByRole('list', {
      name: 'What this affects, counted now',
    });
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      'Stops 2 running turns',
      'Cancels 1 queued turn',
      'Closes the agents and terminals in 1 running sandbox; its files stay',
      'Cancels 3 environment tests, prebuilds and actions',
      'Pauses 4 waiting messages',
      'Pauses 1 active goal',
      'Signs out 3 sessions',
      'Owns 1 team alone',
      'Owns 2 teams other members use',
    ]);
    expectReady(within(dialog).getByRole('button', { name: 'Suspend account' }));
  });
  it('counts again each time it opens, holding Confirm until the new count arrives', async () => {
    const second = deferred<admin.AccountImpact>();
    vi.mocked(admin.getAccountImpact)
      .mockResolvedValueOnce(NOTHING)
      .mockReturnValueOnce(second.promise);
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    let dialog = confirmStep('Suspend account');
    expect(await within(dialog).findByText('No running turns')).toBeVisible();
    expectReady(within(dialog).getByRole('button', { name: 'Suspend account' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Go back' }));

    // A turn started meanwhile: opening again counts again, and waits for it.
    fireEvent.click(screen.getByRole('button', { name: 'Suspend account' }));
    dialog = screen.getByRole('alertdialog');
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(2);
    expect(within(dialog).getByRole('status')).toHaveTextContent('Counting what this affects…');
    expect(within(dialog).queryByText('No running turns')).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Suspend account' })).toBeDisabled();
    second.resolve(BUSY);
    expect(await within(dialog).findByText('Stops 2 running turns')).toBeVisible();
    expectReady(within(dialog).getByRole('button', { name: 'Suspend account' }));
  });
  it('says a count of nothing in words, and leaves sessions out of withdrawing access', async () => {
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    const dialog = confirmStep('Withdraw access');
    const list = await within(dialog).findByRole('list', {
      name: 'What this affects, counted now',
    });
    expect(within(list).getByText('No running turns')).toBeVisible();
    expect(within(list).getByText('No running sandboxes')).toBeVisible();
    expect(within(list).getByText('Owns no team other members use')).toBeVisible();
    // Withdrawing access keeps the account signed in.
    expect(within(list).queryByText(/sessions?$|No one signed in/)).not.toBeInTheDocument();
  });
  it('lets the administrator confirm when the count fails, and says it failed', async () => {
    vi.mocked(admin.getAccountImpact).mockRejectedValue(new Error('Service unavailable'));
    vi.mocked(accounts.updateAccount).mockResolvedValue(base);
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    const dialog = confirmStep('Close account');
    expect(
      await within(dialog).findByText('Could not count what this affects: Service unavailable'),
    ).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close account' }));
    await waitFor(() => expect(accounts.updateAccount).toHaveBeenCalledWith(base, 'delete', ''));
  });
  it('counts nothing for a step that ends no access', () => {
    render(
      <ActionEditor account={{ ...base, is_admin: true }} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
    const dialog = confirmStep('Remove administrator');
    expect(within(dialog).queryByRole('status')).not.toBeInTheDocument();
    expectReady(within(dialog).getByRole('button', { name: 'Remove administrator' }));
    expect(admin.getAccountImpact).not.toHaveBeenCalled();
  });
  it('counts in the administrator’s language', async () => {
    vi.mocked(admin.getAccountImpact).mockResolvedValue(BUSY);
    renderInChinese(base);
    chooseOption(await screen.findByRole('combobox', { name: '操作' }), '关闭账号');
    fireEvent.click(screen.getByRole('button', { name: '关闭账号' }));
    const list = await screen.findByRole('list', { name: '此操作影响的内容（当前统计）' });
    expect(within(list).getByText('停止 2 个运行中的轮次')).toBeVisible();
    expect(within(list).getByText('退出 3 个登录会话')).toBeVisible();
  });
});

describe('the erasure of a closed account', () => {
  it('lists what erasing waits for, marked, and what it settles', async () => {
    vi.mocked(admin.getAccountImpact).mockResolvedValue({
      ...NOTHING,
      sandboxes: 2,
      teams_shared: 1,
      teams_alone: 1,
      team_environments: 1,
      retained_archives: 3,
      retained_snapshots: 1,
      hosts_to_clear: ['gpu-1', 'gpu-2'],
      left_on_removed_hosts: [
        {
          host: 'gpu-3',
          sandboxes: [
            { id: 'asbx_1', container_name: 'chat-1', generation: 1 },
            { id: 'asbx_2', container_name: 'chat-2', generation: 2 },
          ],
          environment_runs: [{ id: 'erun_1', container_name: 'chat-3', generation: 1 }],
        },
      ],
      termination_open: true,
    });
    render(<ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />);
    const list = await screen.findByRole('list', { name: 'What this affects, counted now' });
    const marked = (text: string) => within(list).getByText(text).className.includes('warning');
    expect(marked('Its work is still being stopped: erase once it has')).toBe(true);
    expect(marked('2 sandboxes not deleted yet: delete them under Admin → Sandboxes first')).toBe(
      true,
    );
    expect(marked('1 team other members use: hand it over first')).toBe(true);
    expect(marked('No environment runs waiting for a host')).toBe(false);
    expect(marked('No environment actions running')).toBe(false);
    expect(marked('Deletes 1 team it owns alone')).toBe(false);
    expect(marked('1 team environment it made stays with its team')).toBe(false);
    expect(marked('3 sandbox archives stay in object storage')).toBe(false);
    expect(marked('1 environment snapshot stays in object storage')).toBe(false);
    expect(
      marked(
        'Asks these servers to delete any copies moved sandboxes left there; they must be online: gpu-1, gpu-2',
      ),
    ).toBe(false);
    expect(
      marked(
        'The removed server gpu-3 may still hold files, which cannot be deleted from here. Sandboxes: asbx_1 (chat-1), asbx_2 (chat-2). Environment runs: erun_1 (chat-3).',
      ),
    ).toBe(false);
  });
  it('counts turns before the termination pass, and nothing once both are done', () => {
    const lines = (impact: admin.AccountImpact) =>
      impactLines(en, impact, 'erase').map(({ text }) => text);
    expect(lines({ ...NOTHING, running_turns: 1, termination_open: true })[0]).toBe(
      '1 turn still running or queued: erase once it stops',
    );
    expect(lines({ ...NOTHING, resident_chats: 1 })[0]).toBe(
      'Its work is still being stopped: erase once it has',
    );
    expect(lines(NOTHING)).toEqual([
      'No work running',
      'No sandboxes left',
      'No environment runs waiting for a host',
      'No environment actions running',
      'No team other members use',
      'No team it owns alone',
      'No team environments it made',
      'No sandbox archives',
      'No environment snapshots',
      'No servers to ask about copies of moved sandboxes',
      'No files left on removed servers',
    ]);
  });
});

describe('environment actions erasure waits for', () => {
  it('are listed and marked, as erasure refuses while one still runs', async () => {
    vi.mocked(admin.getAccountImpact).mockResolvedValue({ ...NOTHING, environment_actions: 2 });
    render(<ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />);
    const list = await screen.findByRole('list', { name: 'What this affects, counted now' });
    expect(
      within(list).getByText('2 environment actions still running: erase once they stop'),
    ).toHaveClass('text-status-warning');
    expect(
      impactLines(en, { ...NOTHING, environment_actions: 1 }, 'erase').find(({ blocks }) => blocks),
    ).toEqual({ text: '1 environment action still running: erase once it stops', blocks: true });
    expect(
      impactLines(zh, { ...NOTHING, environment_actions: 3 }, 'erase').map(({ text }) => text),
    ).toContain('3 个环境操作仍在运行：停止后再擦除');
  });
});

describe('the Erase panel while the account’s work is still being stopped', () => {
  it('waits for turns, the termination pass, live sandboxes, and host work', () => {
    expect(stillStopping(NOTHING)).toBe(false);
    // Sandboxes not deleted and shared teams wait for the administrator, not for time.
    expect(stillStopping({ ...NOTHING, sandboxes: 2, teams_shared: 1, retained_archives: 1 })).toBe(
      false,
    );
    for (const waiting of [
      { running_turns: 1 },
      { queued_turns: 1 },
      { resident_chats: 1 },
      { live_sandboxes: 1 },
      { unsettled_environment_runs: 1 },
      { environment_actions: 1 },
      { termination_open: true },
    ])
      expect(stillStopping({ ...NOTHING, ...waiting })).toBe(true);
  });
  /** Lets the panel's first counts arrive; a findBy query would wait on the faked timers. */
  const counted = () => act(async () => vi.advanceTimersByTimeAsync(0));
  it('counts again every few seconds, and stops once nothing is waiting', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    vi.mocked(admin.getAccountImpact)
      .mockResolvedValueOnce({ ...NOTHING, termination_open: true })
      .mockResolvedValueOnce({ ...NOTHING, environment_actions: 1 })
      .mockResolvedValue(NOTHING);
    render(<ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />);
    await counted();
    expect(screen.getByText('Its work is still being stopped: erase once it has')).toBeVisible();
    expect(admin.getAccountImpact).toHaveBeenCalledOnce();

    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS - 1));
    expect(admin.getAccountImpact).toHaveBeenCalledOnce();
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(2);
    // The last counts stay on screen until the new ones replace them.
    expect(screen.queryByText('Counting what this affects…')).not.toBeInTheDocument();
    expect(screen.getByText('No work running')).toBeVisible();
    expect(
      screen.getByText('1 environment action still running: erase once it stops'),
    ).toBeVisible();

    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS));
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(3);
    expect(screen.getByText('No environment actions running')).toBeVisible();
    // Nothing is waiting now: no more reads.
    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS * 4));
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(3);
  });
  it('keeps the last counts when a read fails, and tries again', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    vi.mocked(admin.getAccountImpact)
      .mockResolvedValueOnce({ ...NOTHING, running_turns: 1 })
      .mockRejectedValueOnce(new Error('Service unavailable'))
      .mockResolvedValue(NOTHING);
    render(<ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />);
    const working = '1 turn still running or queued: erase once it stops';
    await counted();
    expect(screen.getByText(working)).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS));
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(2);
    expect(screen.getByText(working)).toBeVisible();
    expect(screen.queryByText(/Could not count/)).not.toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS));
    expect(screen.getByText('No work running')).toBeVisible();
  });
  it('stops counting once the panel closes', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    vi.mocked(admin.getAccountImpact).mockResolvedValue({ ...NOTHING, termination_open: true });
    const { unmount } = render(
      <ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />,
    );
    await counted();
    expect(screen.getByText('Its work is still being stopped: erase once it has')).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS));
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(2);
    unmount();
    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS * 3));
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(2);
  });

  it('does not count while the tab is hidden, and counts at once when it is shown again', async () => {
    vi.useFakeTimers({
      toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'],
    });
    vi.mocked(admin.getAccountImpact).mockResolvedValue({ ...NOTHING, termination_open: true });
    render(<ActionEditor account={closed} onDone={vi.fn()} onCancel={vi.fn()} />);
    await counted();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    fireEvent(document, new Event('visibilitychange'));
    await act(async () => vi.advanceTimersByTimeAsync(RECOUNT_MS * 10));
    expect(admin.getAccountImpact).toHaveBeenCalledOnce();
    hidden.mockReturnValue(false);
    fireEvent(document, new Event('visibilitychange'));
    await counted();
    expect(admin.getAccountImpact).toHaveBeenCalledTimes(2);
    hidden.mockRestore();
  });
});

describe('the comparison of Withdraw access, Suspend, Close and Erase', () => {
  it('opens from the action menu with what each does to sign-in, access, work and data', () => {
    render(<ActionEditor account={base} onDone={vi.fn()} onCancel={vi.fn()} />);
    const toggle = screen.getByText('Compare Withdraw access, Suspend, Close and Erase');
    fireEvent.click(toggle);
    const table = screen.getByRole('table', {
      name: 'What each of the four actions does to an account',
    });
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Effect', 'Withdraw access', 'Suspend', 'Close', 'Erase']);
    const row = (name: string) =>
      within(table).getByRole('rowheader', { name }).closest('tr')!.querySelectorAll('td');
    const cells = (name: string) => Array.from(row(name)).map((cell) => cell.textContent);
    expect(cells('Can sign in')).toEqual([
      'Yes, to see the decision and apply again',
      'No; shown the suspension message',
      'No; signed out and taken off every browser',
      'No, never again',
    ]);
    // What the first three share is said once, across their three columns.
    const spans = (name: string) =>
      Array.from(row(name)).map((cell) => [cell.textContent, cell.colSpan]);
    expect(spans('Agent access')).toEqual([
      ['Withdrawn, administrator too', 3],
      ['None; the account is gone', 1],
    ]);
    expect(spans('Running work')).toEqual([
      ['Stopped', 3],
      ['Must have stopped first', 1],
    ]);
    expect(spans('Data kept')).toEqual([
      ['Yes', 3],
      [
        'No; only the audit log, sandbox archives, environment snapshots and files on removed servers stay',
        1,
      ],
    ]);
    expect(cells('Undone by')).toEqual([
      'Approve access again',
      'Restore account, then approve access',
      'Reopen account, then approve access',
      'Nothing: it cannot be undone',
    ]);
  });
  it('is in the administrator’s language, and gone once the account is erased', async () => {
    renderInChinese(base);
    fireEvent.click(await screen.findByText('比较“撤销权限”“停用”“关闭”和“擦除”'));
    const table = screen.getByRole('table', { name: '这四个操作分别会对账号做什么' });
    expect(within(table).getByRole('columnheader', { name: '关闭' })).toBeInTheDocument();
    expect(within(table).getByRole('rowheader', { name: '能否登录' })).toBeInTheDocument();
    cleanup();
    window.localStorage.clear();
    render(
      <ActionEditor
        account={{ ...closed, erased_at: '2026-10-29T01:00:00Z' }}
        onDone={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.queryByText(/^Compare /)).not.toBeInTheDocument();
  });
});
