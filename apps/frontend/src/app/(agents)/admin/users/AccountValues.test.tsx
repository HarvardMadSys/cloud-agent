// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import toast from 'react-hot-toast';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { ToastProvider } from '@/components/providers/ToastProvider';
import { openReview, saveBar, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ValueEditing } from '@/components/features/admin/values/ValueEditing';
import { useGivenReviewWords, useValueWords } from '@/components/features/admin/values/valueWords';
import * as admin from '@/lib/api/accountAdmin';
import type { AccountEntry, RunningTurns } from '@/lib/api/accounts';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { LanguageMenu } from '@/test/locale';

import { AccountValues, useAccountValues } from './AccountValues';
import { UserValueWords } from './valueWords';

vi.mock('@/lib/api/accountAdmin', () => ({ saveAccountValues: vi.fn(), getAccount: vi.fn() }));

const byDefault: RunningTurns = { mode: 'default', limit: null, default_limit: 3 };
const own = (limit: number): RunningTurns => ({ ...byDefault, mode: 'limited', limit });

const at = (version: number, over: Partial<AccountEntry> = {}): AccountEntry => ({
  id: '01ADA',
  email: 'ada@example.edu',
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: {
    status: 'approved',
    purpose: '',
    review_reason: null,
    version,
    submitted_at: null,
    reviewed_at: null,
  },
  created_at: '2026-10-01T12:00:00Z',
  running_turns: byDefault,
  admin_note: null,
  suspension_message: null,
  ...over,
});

/** Shows the account as a later read has it. */
let readAgain: (account: AccountEntry) => void;

/** The page's part. */
function Page({ first, onSaved }: { first: AccountEntry; onSaved: () => void }) {
  const [account, setAccount] = useState(first);
  readAgain = (now) => act(() => setAccount(now));
  const editor = useAccountValues({ account, keep: setAccount, onSaved });
  return (
    <>
      <AccountValues editor={editor} account={account} />
      <ValueEditing editor={editor} takesNote />
    </>
  );
}
const show = (first: AccountEntry) => {
  const onSaved = vi.fn();
  render(
    <LocaleProvider>
      <ToastProvider />
      <LanguageMenu />
      <UserValueWords>
        <Page first={first} onSaved={onSaved} />
      </UserValueWords>
    </LocaleProvider>,
  );
  return onSaved;
};

const box = (name: string) => screen.getByRole('textbox', { name });
const CAP = 'Running turns';
const NOTE = 'Note for administrators';
const MESSAGE = 'Suspension message';
const type = (name: string, value: string) => fireEvent.change(box(name), { target: { value } });
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const review = async () => {
  const dialog = await openReview();
  saveIn(dialog);
  return dialog;
};
const sent = () => vi.mocked(admin.saveAccountValues).mock.calls.map(([, values]) => values);
const changedElsewhere = new APIError('version_conflict', 'The account changed.', 409);

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  window.localStorage.clear();
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
});

describe('what is set for one account', () => {
  it('is saved in one request that has only what was changed, and put back with Undo', async () => {
    const saved = at(8, { running_turns: own(5), admin_note: 'VIP', suspension_message: 'Bye' });
    vi.mocked(admin.saveAccountValues).mockResolvedValueOnce(saved);
    const onSaved = show(at(7, { suspension_message: 'Bye' }));
    type(CAP, '5');
    type(NOTE, 'VIP ');
    const dialog = await openReview();
    expect(dialog).toHaveTextContent(
      /LimitsRunning turnsApplies to new turns.*From3, as every user/,
    );
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Note (optional)' }), {
      target: { value: 'Asked by mail' },
    });
    saveIn(dialog);
    expect(await screen.findByText('2 changes saved')).toBeVisible();
    expect(admin.saveAccountValues).toHaveBeenCalledWith(
      '01ADA',
      {
        running_turns: { mode: 'limited', limit: 5 },
        admin_note: 'VIP ',
        note: 'Asked by mail',
        expected_version: 7,
      },
      expect.any(AbortSignal),
    );
    expect(onSaved).toHaveBeenCalled();
    expect(box(CAP)).toHaveValue('5');
    expect(box(NOTE)).toHaveValue('VIP');

    vi.mocked(admin.saveAccountValues).mockResolvedValueOnce(at(9, { suspension_message: 'Bye' }));
    press('Undo');
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(sent()[1]).toEqual({ running_turns: null, admin_note: null, expected_version: 8 });
    expect(box(CAP)).toHaveValue('3');
  });

  it.each([
    ['0', { mode: 'unlimited' }],
    ['5', { mode: 'limited', limit: 5 }],
    ['10000', { mode: 'limited', limit: 10_000 }],
  ])('takes %s as the limit', async (typed, running_turns) => {
    vi.mocked(admin.saveAccountValues).mockResolvedValue(at(8));
    show(at(7));
    type(CAP, typed);
    await review();
    await waitFor(() => expect(sent()).toEqual([{ running_turns, expected_version: 7 }]));
  });

  it.each([
    ['-2', 'Between 0 and 10,000.'],
    ['1.5', 'Enter a whole number.'],
    ['10001', 'Between 0 and 10,000.'],
    ['many', 'Enter a number.'],
    ['', 'Enter a number.'],
  ])('refuses %s as the limit', (typed, said) => {
    show(at(7, { running_turns: own(5) }));
    type(CAP, typed);
    expect(box(CAP)).toBeInvalid();
    expect(screen.getByRole('alert')).toHaveTextContent(said);
    expect(within(saveBar()).getByRole('button', { name: 'Review' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
  });

  it('says whether the limit is the one of every user, and goes back to it', async () => {
    show(at(7));
    expect(box(CAP)).toHaveAccessibleDescription('Same as every user');
    cleanup();
    show(at(7, { running_turns: { ...byDefault, default_limit: null } }));
    expect(box(CAP)).toHaveValue('0');
    expect(box(CAP)).toHaveAccessibleDescription(/^No limit, as every user/);
    cleanup();
    vi.mocked(admin.saveAccountValues).mockResolvedValue(at(8));
    show(at(7, { running_turns: { ...byDefault, mode: 'unlimited' } }));
    expect(box(CAP)).toHaveAccessibleDescription(/^No limit · Every user: 3/);
    press('Use here too');
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('FromNo limitto3, as every user');
    saveIn(dialog);
    await waitFor(() => expect(sent()).toEqual([{ running_turns: null, expected_version: 7 }]));
  });

  it('can keep for the account the number that everybody has now', async () => {
    vi.mocked(admin.saveAccountValues).mockResolvedValue(at(8, { running_turns: own(3) }));
    show(at(7));
    press('About Running turns');
    const notes = await screen.findByRole('dialog', { name: 'About Running turns' });
    expect(notes).toHaveTextContent('Every user3Allowed0 to 10,000Applies toNew turns');
    fireEvent.click(within(notes).getByRole('button', { name: 'Keep this value for this user' }));
    await review();
    await waitFor(() => expect(sent()[0].running_turns).toEqual({ mode: 'limited', limit: 3 }));
    await waitFor(() => expect(box(CAP)).toHaveAccessibleDescription(/^Every user: 3/));
  });

  it('can have no limit whatever the number for everybody becomes, which no typing says', async () => {
    const none = { ...byDefault, default_limit: null };
    const unlimited = { ...none, mode: 'unlimited' as const };
    vi.mocked(admin.saveAccountValues).mockResolvedValue(at(8, { running_turns: unlimited }));
    show(at(7, { running_turns: none }));
    type(CAP, '5');
    type(CAP, '0');
    expect(box(CAP)).toHaveAccessibleDescription(/^No limit, as every user/);
    const keep = screen.getByRole('button', { name: 'Keep for this user' });
    keep.focus();
    fireEvent.click(keep);
    expect(box(CAP)).toHaveFocus();
    expect(box(CAP)).toHaveAccessibleDescription(/^Was no limit, as every user/);
    const dialog = await openReview();
    expect(dialog).toHaveTextContent('FromNo limit, as every usertoNo limit');
    saveIn(dialog);
    await waitFor(() =>
      expect(sent()).toEqual([{ running_turns: { mode: 'unlimited' }, expected_version: 7 }]),
    );
    await waitFor(() =>
      expect(box(CAP)).toHaveAccessibleDescription(/^No limit · Every user: no limit/),
    );
  });

  it('is nothing for an erased account, and has no limit where the service has none', () => {
    show(at(7, { erased_at: '2026-12-01T00:00:00Z' }));
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    cleanup();
    show(at(7, { running_turns: undefined }));
    expect(screen.getAllByRole('textbox')).toHaveLength(2);
  });

  it('is in the language of the administrator throughout', async () => {
    vi.mocked(admin.saveAccountValues).mockResolvedValue(at(8, { running_turns: own(5) }));
    show(at(7));
    press('简体中文');
    type('同时运行的轮次', '5');
    fireEvent.click(within(document.body).getByRole('button', { name: '查看更改' }));
    const dialog = await screen.findByRole('dialog', { name: '查看 1 项更改' });
    expect(dialog.textContent?.replace('Ctrl Enter', '')).not.toMatch(/[A-Za-z]/);
    fireEvent.click(within(dialog).getByRole('button', { name: '保存' }));
    expect(await screen.findByText('已保存 1 项更改')).toBeVisible();
  });

  it('has a sentence in that language for everything the shared parts can say', () => {
    let said: object[] = [];
    function Words() {
      said = [useValueWords(), useGivenReviewWords()!];
      return null;
    }
    render(
      <LocaleProvider>
        <LanguageMenu />
        <UserValueWords>
          <Words />
        </UserValueWords>
      </LocaleProvider>,
    );
    press('简体中文');
    const english = (words: object): string[] =>
      Object.entries(words).flatMap(([name, word]: [string, unknown]) => {
        // An account has no switch, no list, no secret and no key.
        if (name === 'settings') return [];
        if (typeof word === 'object' && word) return english(word);
        if (name === 'list' || name === 'lang') return [];
        const text = typeof word === 'function' ? word(2, 3) : word;
        return /^[^A-Za-z]*$/.test(text) && /[^ -~]/.test(text) ? [] : [name];
      });
    expect(said.flatMap(english)).toEqual([]);
  });

  it('names in that language what Undo cannot put back, since it was there already', async () => {
    const theirs = { admin_note: '助教', suspension_message: '请联系实验室' };
    vi.mocked(admin.saveAccountValues)
      .mockRejectedValueOnce(changedElsewhere)
      .mockResolvedValueOnce(at(9, { ...theirs, running_turns: own(5) }));
    vi.mocked(admin.getAccount).mockResolvedValue(at(8, theirs));
    show(at(7));
    press('简体中文');
    type('同时运行的轮次', '5');
    type('管理员备注', '助教');
    type('账号停用提示', '请联系实验室');
    press('查看更改');
    const dialog = await screen.findByRole('dialog', { name: '查看 3 项更改' });
    fireEvent.click(within(dialog).getByRole('button', { name: '保存' }));
    expect(
      await screen.findByText('已保存 3 项更改。撤销时不会改回管理员备注和账号停用提示。'),
    ).toBeVisible();
    expect(sent()[1]).toEqual({
      running_turns: { mode: 'limited', limit: 5 },
      expected_version: 8,
    });
  });
});

describe('with the page of another account open meanwhile', () => {
  const ben = at(3, { id: '01BEN', running_turns: own(9), admin_note: 'Ben' });
  const bensPage = () => {
    expect(box(CAP)).toHaveValue('9');
    expect(box(NOTE)).toHaveValue('Ben');
  };

  it('an answer does not put the one that was saved on it', async () => {
    const answer = deferred<AccountEntry>();
    vi.mocked(admin.saveAccountValues).mockReturnValue(answer.promise);
    show(at(7));
    type(NOTE, 'Ada');
    await review();
    await waitFor(() => expect(admin.saveAccountValues).toHaveBeenCalled());
    readAgain(ben);
    await act(async () => answer.resolve(at(8, { admin_note: 'Ada' })));
    expect(await screen.findByText('1 change saved')).toBeVisible();
    bensPage();
  });

  it('Undo puts back the one that was saved, and not the one that is open', async () => {
    const saved = at(8, { running_turns: own(5) });
    vi.mocked(admin.saveAccountValues).mockResolvedValueOnce(saved).mockResolvedValueOnce(at(9));
    vi.mocked(admin.getAccount).mockResolvedValue(saved);
    show(at(7));
    type(CAP, '5');
    await review();
    await screen.findByText('1 change saved');
    readAgain(ben);
    press('Undo');
    expect(await screen.findByText('Changed back')).toBeVisible();
    expect(vi.mocked(admin.getAccount).mock.calls.map(([id]) => id)).toEqual(['01ADA']);
    expect(vi.mocked(admin.saveAccountValues).mock.calls.map(([id]) => id)).toEqual([
      '01ADA',
      '01ADA',
    ]);
    expect(sent()[1]).toEqual({ running_turns: null, expected_version: 8 });
    bensPage();
  });
});

describe('an account that has changed since it was read', () => {
  it('keeps what is typed when the page reads the account again, and asks which one stays', async () => {
    vi.mocked(admin.saveAccountValues).mockResolvedValue(at(9, { running_turns: own(5) }));
    show(at(7));
    type(CAP, '5');
    readAgain(at(8, { running_turns: own(7), admin_note: 'Theirs' }));
    expect(box(CAP)).toHaveValue('5');
    expect(saveBar()).toHaveTextContent('1 unsaved change');
    // What was not touched is what they wrote.
    expect(box(NOTE)).toHaveValue('Theirs');

    const dialog = await openReview();
    expect(within(dialog).getByText('This was changed to 7 meanwhile.')).toBeVisible();
    expect(within(dialog).getByRole('button', { name: 'Save' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    press('Keep mine');
    saveIn(dialog);
    await waitFor(() =>
      expect(sent()).toEqual([
        { running_turns: { mode: 'limited', limit: 5 }, expected_version: 8 },
      ]),
    );
  });

  it('takes a change of what nobody else changed, at its new version', async () => {
    vi.mocked(admin.saveAccountValues)
      .mockRejectedValueOnce(changedElsewhere)
      .mockResolvedValueOnce(at(9, { admin_note: 'Mine', suspension_message: 'Theirs' }));
    vi.mocked(admin.getAccount).mockResolvedValue(at(8, { suspension_message: 'Theirs' }));
    show(at(7));
    type(NOTE, 'Mine');
    await review();
    expect(await screen.findByText('1 change saved')).toBeVisible();
    expect(sent().map(({ expected_version }) => expected_version)).toEqual([7, 8]);
    expect(box(MESSAGE)).toHaveValue('Theirs');
  });

  it('asks which value stays where both changed the same one', async () => {
    vi.mocked(admin.saveAccountValues)
      .mockRejectedValueOnce(changedElsewhere)
      .mockResolvedValueOnce(at(9, { running_turns: own(5) }));
    vi.mocked(admin.getAccount).mockResolvedValue(at(8, { running_turns: own(7) }));
    show(at(7));
    type(CAP, '5');
    type(NOTE, 'Mine');
    const dialog = await review();
    expect(await within(dialog).findByText('This was changed to 7 meanwhile.')).toBeVisible();
    expect(admin.saveAccountValues).toHaveBeenCalledTimes(1);
    press('Keep mine');
    saveIn(dialog);
    await waitFor(() =>
      expect(sent()[1]).toEqual({
        running_turns: { mode: 'limited', limit: 5 },
        admin_note: 'Mine',
        expected_version: 8,
      }),
    );
  });

  it('says that the limit is the one of every user again, and drops mine for theirs', async () => {
    vi.mocked(admin.saveAccountValues).mockRejectedValueOnce(changedElsewhere);
    vi.mocked(admin.getAccount).mockResolvedValue(at(8));
    show(at(7, { running_turns: own(7) }));
    type(CAP, '5');
    await review();
    expect(
      await screen.findByText('This was changed to the value for every user meanwhile.'),
    ).toBeVisible();
    press('Keep theirs');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(box(CAP)).toHaveValue('3');
    expect(admin.saveAccountValues).toHaveBeenCalledTimes(1);
  });
});

describe('a save whose answer was lost', () => {
  const lost = new APIError('NETWORK_ERROR', 'Network error');

  it('counts as done where the account has the values', async () => {
    vi.mocked(admin.saveAccountValues).mockRejectedValue(lost);
    vi.mocked(admin.getAccount).mockResolvedValue(at(8, { admin_note: 'Mine' }));
    show(at(7));
    type(NOTE, 'Mine');
    await review();
    expect(await screen.findByText('1 change saved')).toBeVisible();
    expect(admin.saveAccountValues).toHaveBeenCalledTimes(1);
    expect(box(NOTE)).toHaveValue('Mine');
  });

  it('is said otherwise, and can be sent again', async () => {
    vi.mocked(admin.saveAccountValues)
      .mockRejectedValueOnce(lost)
      .mockResolvedValueOnce(at(8, { admin_note: 'Mine' }));
    vi.mocked(admin.getAccount).mockResolvedValueOnce(at(7));
    show(at(7));
    type(NOTE, 'Mine');
    const dialog = await review();
    expect(
      await within(dialog).findByText(/^The answer was lost\. The account does not/),
    ).toBeVisible();
    expect(admin.saveAccountValues).toHaveBeenCalledTimes(1);
    saveIn(dialog);
    expect(await screen.findByText('1 change saved')).toBeVisible();
  });

  it('may have been done where the account cannot be read either', async () => {
    vi.mocked(admin.saveAccountValues).mockRejectedValue(lost);
    vi.mocked(admin.getAccount).mockRejectedValue(lost);
    show(at(7));
    type(NOTE, 'Mine');
    const dialog = await review();
    expect(await within(dialog).findByText(/It may have been done\.$/)).toBeVisible();
  });
});

it('says why the service refused, and has the account read again', async () => {
  vi.mocked(admin.saveAccountValues).mockRejectedValue(
    new APIError('account_erased', 'This account was erased.', 409),
  );
  const onSaved = show(at(7));
  type(NOTE, 'Mine');
  const dialog = await review();
  expect(await within(dialog).findByText('This account was erased.')).toBeVisible();
  expect(onSaved).toHaveBeenCalledOnce();
  expect(admin.getAccount).not.toHaveBeenCalled();
});
