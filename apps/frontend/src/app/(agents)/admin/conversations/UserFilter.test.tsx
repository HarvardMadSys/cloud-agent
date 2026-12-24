// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { defaultRunningTurns } from '@/test/accounts';

vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(),
}));

import { listAccounts } from '@/lib/api/accounts';
import { accountChoice, UserFilter } from './UserFilter';

function account(id: string, email: string | null, name?: string): AccountEntry {
  return {
    id,
    email,
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: { status: 'approved', version: 1 } as AccountEntry['waitlist'],
    created_at: '2026-09-01T00:00:00Z',
    running_turns: defaultRunningTurns,
    identity: name ? ({ user_name: name } as AccountEntry['identity']) : null,
  };
}

const ADA = account('acct-ada', 'ada@example.com', 'Ada Lovelace');
const ALAN = account('acct-alan', 'alan@example.com');

/** The filter as Activity holds it: the applied account ID is the page's state. */
function Filter({
  initial,
  onChange = vi.fn(),
}: {
  initial?: string;
  onChange?: (id?: string) => void;
}) {
  const [userId, setUserId] = useState(initial);
  return (
    <UserFilter
      userId={userId}
      onChange={(next) => {
        onChange(next);
        setUserId(next);
      }}
    />
  );
}

function field() {
  return screen.getByRole('combobox', { name: 'User' });
}

function type(text: string) {
  fireEvent.change(screen.getByLabelText('User'), { target: { value: text } });
}

beforeEach(() => {
  vi.mocked(listAccounts).mockReset();
  vi.mocked(listAccounts).mockResolvedValue({ accounts: [ADA, ALAN], total: 2 });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('accountChoice', () => {
  it('names an account by its name, then how it signs in', () => {
    expect(accountChoice(ADA)).toBe('Ada Lovelace · ada@example.com');
    expect(accountChoice(ALAN)).toBe('alan@example.com');
    // An account with no name and no sign-in is its ID.
    expect(accountChoice(account('acct-bare', null))).toBe('acct-bare');
  });
});

describe('UserFilter', () => {
  it('searches accounts once two characters are typed and applies the chosen account’s ID', async () => {
    const onChange = vi.fn();
    render(<Filter onChange={onChange} />);
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    type('a');
    await act(() => vi.advanceTimersByTimeAsync(300));
    expect(listAccounts).not.toHaveBeenCalled();
    vi.useRealTimers();

    type('al');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    expect(listAccounts).toHaveBeenCalledTimes(1);
    expect(vi.mocked(listAccounts).mock.calls[0][3]).toEqual({ q: 'al' });
    fireEvent.click(screen.getByRole('option', { name: 'alan@example.com' }));

    expect(onChange).toHaveBeenCalledExactlyOnceWith('acct-alan');
    // The chosen user replaces the field, with the button that removes it in focus.
    const remove = screen.getByRole('button', { name: 'Remove the user filter' });
    expect(remove).toHaveFocus();
    expect(screen.getByTitle('alan@example.com · acct-alan')).toHaveTextContent('alan@example.com');
    // A name already known is not read again.
    expect(listAccounts).toHaveBeenCalledTimes(1);

    fireEvent.click(remove);
    expect(onChange).toHaveBeenLastCalledWith(undefined);
    expect(screen.getByLabelText('User')).toHaveFocus();
    expect(screen.getByLabelText('User')).toHaveValue('');
  });

  it('applies the one matching account on Enter, and typed text that matches none as an ID', async () => {
    const onChange = vi.fn();
    vi.mocked(listAccounts).mockResolvedValueOnce({ accounts: [ADA], total: 1 });
    render(<Filter onChange={onChange} />);
    type('Lovelace');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    fireEvent.submit(field().closest('form')!);
    expect(onChange).toHaveBeenLastCalledWith('acct-ada');
    expect(screen.getByTitle('Ada Lovelace · ada@example.com · acct-ada')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'Remove the user filter' }));
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [], total: 0 });
    type('acct-gone');
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(2));
    fireEvent.submit(screen.getByLabelText('User').closest('form')!);
    // An account search knows no deleted or external user; their ID still filters.
    expect(onChange).toHaveBeenLastCalledWith('acct-gone');
  });

  it('waits on Enter for the search of exactly the typed text', async () => {
    const onChange = vi.fn();
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [ADA], total: 1 });
    render(<Filter onChange={onChange} />);
    type('Lovelace');
    // Enter before typing paused long enough for a search: it runs one now.
    fireEvent.submit(screen.getByLabelText('User').closest('form')!);
    expect(onChange).not.toHaveBeenCalled();
    await waitFor(() => expect(onChange).toHaveBeenCalledExactlyOnceWith('acct-ada'));
    expect(vi.mocked(listAccounts).mock.calls[0][3]).toEqual({ q: 'Lovelace' });
    expect(screen.getByTitle('Ada Lovelace · ada@example.com · acct-ada')).toBeVisible();

    // A letter typed after the results for the shorter text arrived.
    fireEvent.click(screen.getByRole('button', { name: 'Remove the user filter' }));
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [ADA, ALAN], total: 2 });
    type('al');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [ALAN], total: 1 });
    fireEvent.change(field(), { target: { value: 'ala' } });
    // The results for 'al' are no longer offered.
    fireEvent.submit(screen.getByRole('textbox', { name: 'User' }).closest('form')!);
    // Still the removal: nothing is applied before the search for 'ala' answers.
    expect(onChange).toHaveBeenLastCalledWith(undefined);
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith('acct-alan'));
    expect(vi.mocked(listAccounts).mock.lastCall?.[3]).toEqual({ q: 'ala' });
  });

  it('drops a waiting Enter when typing goes on', async () => {
    const onChange = vi.fn();
    let answer: (page: { accounts: AccountEntry[]; total: number }) => void = () => undefined;
    vi.mocked(listAccounts).mockImplementationOnce(
      () => new Promise((resolve) => (answer = resolve)),
    );
    render(<Filter onChange={onChange} />);
    type('Lovelace');
    fireEvent.submit(screen.getByLabelText('User').closest('form')!);
    type('Lovelace, Ada');
    answer({ accounts: [ADA], total: 1 });
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(2));
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByLabelText('User')).toHaveValue('Lovelace, Ada');
  });

  it('applies typed text that several accounts match as typed, without guessing one', async () => {
    const onChange = vi.fn();
    render(<Filter onChange={onChange} />);
    type('example');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    expect(
      within(screen.getByRole('listbox'))
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Ada Lovelace · ada@example.com', 'alan@example.com']);
    fireEvent.submit(field().closest('form')!);
    // Neither account is the text, so the text is what is applied.
    expect(onChange).toHaveBeenLastCalledWith('example');
  });

  it('names a user a link applied, and shows the ID when no account has it', async () => {
    vi.mocked(listAccounts).mockResolvedValueOnce({ accounts: [ADA], total: 1 });
    const view = render(<Filter initial="acct-ada" />);
    expect(screen.getByTitle('acct-ada')).toHaveTextContent('acct-ada');
    await screen.findByText('Ada Lovelace · ada@example.com');
    expect(vi.mocked(listAccounts).mock.calls[0][3]).toEqual({ q: 'acct-ada' });
    view.unmount();

    vi.mocked(listAccounts).mockRejectedValueOnce(new Error('offline'));
    render(<Filter initial="acct-ada" />);
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(2));
    expect(screen.getByTitle('acct-ada')).toHaveTextContent('acct-ada');
  });

  it('offers nothing when the search fails, and still applies what was typed', async () => {
    const onChange = vi.fn();
    vi.mocked(listAccounts).mockRejectedValue(new Error('No accounts here'));
    render(<Filter onChange={onChange} />);
    type('acct-7');
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('textbox', { name: 'User' })).not.toHaveAttribute('aria-expanded');
    fireEvent.submit(screen.getByLabelText('User').closest('form')!);
    expect(onChange).toHaveBeenLastCalledWith('acct-7');

    // Also when Enter waited for that search.
    fireEvent.click(screen.getByRole('button', { name: 'Remove the user filter' }));
    type('acct-8');
    fireEvent.submit(screen.getByLabelText('User').closest('form')!);
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith('acct-8'));
  });
});
