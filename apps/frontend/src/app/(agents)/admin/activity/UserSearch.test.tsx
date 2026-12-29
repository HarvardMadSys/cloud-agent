// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { defaultRunningTurns } from '@/test/accounts';

vi.mock('@/lib/api/accounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accounts')>()),
  listAccounts: vi.fn(),
}));

import { listAccounts } from '@/lib/api/accounts';
import { accountChoice, UserSearch } from './UserSearch';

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

describe('UserSearch', () => {
  it('searches accounts once two characters are typed and applies the chosen account’s ID', async () => {
    const onChoose = vi.fn();
    render(<UserSearch onChoose={onChoose} />);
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

    expect(onChoose).toHaveBeenCalledExactlyOnceWith('acct-alan');
    // The field is empty again, and has the focus for another search.
    expect(screen.getByLabelText('User')).toHaveValue('');
  });

  it('applies the one matching account on Enter, and typed text that matches none as an ID', async () => {
    const onChoose = vi.fn();
    vi.mocked(listAccounts).mockResolvedValueOnce({ accounts: [ADA], total: 1 });
    render(<UserSearch onChoose={onChoose} />);
    type('Lovelace');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    fireEvent.keyDown(field(), { key: 'Enter' });
    expect(onChoose).toHaveBeenLastCalledWith('acct-ada');

    vi.mocked(listAccounts).mockResolvedValue({ accounts: [], total: 0 });
    type('acct-gone');
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(2));
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Enter' });
    // An account search knows no deleted or external user; their ID still filters.
    expect(onChoose).toHaveBeenLastCalledWith('acct-gone');
  });

  it('waits on Enter for the search of exactly the typed text', async () => {
    const onChoose = vi.fn();
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [ADA], total: 1 });
    render(<UserSearch onChoose={onChoose} />);
    type('Lovelace');
    // Enter before typing paused long enough for a search: it runs one now.
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Enter' });
    expect(onChoose).not.toHaveBeenCalled();
    await waitFor(() => expect(onChoose).toHaveBeenCalledExactlyOnceWith('acct-ada'));
    expect(vi.mocked(listAccounts).mock.calls[0][3]).toEqual({ q: 'Lovelace' });

    // A letter typed after the results for the shorter text arrived.
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [ADA, ALAN], total: 2 });
    type('al');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    vi.mocked(listAccounts).mockResolvedValue({ accounts: [ALAN], total: 1 });
    fireEvent.change(field(), { target: { value: 'ala' } });
    // The results for 'al' are no longer offered.
    fireEvent.keyDown(screen.getByRole('searchbox', { name: 'User' }), { key: 'Enter' });
    // Nothing is applied before the search for 'ala' answers.
    expect(onChoose).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(onChoose).toHaveBeenLastCalledWith('acct-alan'));
    expect(vi.mocked(listAccounts).mock.lastCall?.[3]).toEqual({ q: 'ala' });
  });

  it('drops a waiting Enter when typing goes on', async () => {
    const onChoose = vi.fn();
    let answer: (page: { accounts: AccountEntry[]; total: number }) => void = () => undefined;
    vi.mocked(listAccounts).mockImplementationOnce(
      () => new Promise((resolve) => (answer = resolve)),
    );
    render(<UserSearch onChoose={onChoose} />);
    type('Lovelace');
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Enter' });
    type('Lovelace, Ada');
    answer({ accounts: [ADA], total: 1 });
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(2));
    expect(onChoose).not.toHaveBeenCalled();
    expect(screen.getByLabelText('User')).toHaveValue('Lovelace, Ada');
  });

  it('applies typed text that several accounts match as typed, without guessing one', async () => {
    const onChoose = vi.fn();
    render(<UserSearch onChoose={onChoose} />);
    type('example');
    await waitFor(() => expect(field()).toHaveAttribute('aria-expanded', 'true'));
    expect(
      within(screen.getByRole('listbox'))
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Ada Lovelace · ada@example.com', 'alan@example.com']);
    fireEvent.keyDown(field(), { key: 'Enter' });
    // Neither account is the text, so the text is what is applied.
    expect(onChoose).toHaveBeenLastCalledWith('example');
  });

  it('is emptied by Escape, which also drops a waiting Enter', async () => {
    const onChoose = vi.fn();
    render(<UserSearch onChoose={onChoose} />);
    type('Lovelace');
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Enter' });
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Escape' });
    expect(screen.getByLabelText('User')).toHaveValue('');
    await act(async () => {});
    expect(onChoose).not.toHaveBeenCalled();
  });

  it('offers nothing when the search fails, and still applies what was typed', async () => {
    const onChoose = vi.fn();
    vi.mocked(listAccounts).mockRejectedValue(new Error('No accounts here'));
    render(<UserSearch onChoose={onChoose} />);
    type('acct-7');
    await waitFor(() => expect(listAccounts).toHaveBeenCalledTimes(1));
    expect(screen.getByRole('searchbox', { name: 'User' })).not.toHaveAttribute('aria-expanded');
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Enter' });
    expect(onChoose).toHaveBeenLastCalledWith('acct-7');

    // Also when Enter waited for that search.
    type('acct-8');
    fireEvent.keyDown(screen.getByLabelText('User'), { key: 'Enter' });
    await waitFor(() => expect(onChoose).toHaveBeenLastCalledWith('acct-8'));
  });
});
