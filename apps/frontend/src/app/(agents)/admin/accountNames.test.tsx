// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { AccountName, accountIdOf } from './accountNames';

function account(id: string, fields: Partial<AccountEntry> = {}): AccountEntry {
  return {
    id,
    email: null,
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: {
      status: 'approved',
      purpose: '',
      review_reason: null,
      version: 1,
      submitted_at: null,
      reviewed_at: null,
    },
    ...fields,
  } as AccountEntry;
}

afterEach(cleanup);

describe('AccountName (#1719)', () => {
  it('names the accounts of one render in one lookup and links each to Admin → Users', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('01ALICE', { email: 'alice@example.edu' })],
    });
    render(
      <>
        <AccountName id="01ALICE" />
        <AccountName id="admin:01ALICE" />
        <AccountName id="01GONE" />
      </>,
    );
    // The id shows until the name is known.
    expect(screen.getAllByText('01ALICE')).toHaveLength(1);
    await waitFor(() =>
      expect(screen.getAllByRole('link', { name: 'alice@example.edu' })).toHaveLength(2),
    );
    expect(lookupAccounts).toHaveBeenCalledTimes(1);
    expect(vi.mocked(lookupAccounts).mock.calls[0][0]).toEqual(['01ALICE', '01GONE']);
    const [link] = screen.getAllByRole('link', { name: 'alice@example.edu' });
    expect(link).toHaveAttribute('href', '/admin/users?q=01ALICE');
    expect(link).toHaveAttribute('title', 'alice@example.edu · 01ALICE');
    // An id with no account keeps showing the id.
    expect(screen.getByText('01GONE')).toBeInTheDocument();
  });

  it('keeps the id when the lookup fails, and asks again on the next page', async () => {
    vi.mocked(lookupAccounts).mockClear();
    vi.mocked(lookupAccounts).mockRejectedValueOnce(new Error('offline'));
    const first = render(<AccountName id="01BOB" />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalledTimes(1));
    expect(screen.getByText('01BOB')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    first.unmount();
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [account('01BOB', { email: 'bob@example.edu' })],
    });
    render(<AccountName id="01BOB" />);
    expect(await screen.findByRole('link', { name: 'bob@example.edu' })).toBeInTheDocument();
    expect(vi.mocked(lookupAccounts).mock.lastCall?.[0]).toEqual(['01BOB']);
  });

  it('reads an admin actor as its account', () => {
    expect(accountIdOf('admin:01X')).toBe('01X');
    expect(accountIdOf('01X')).toBe('01X');
  });
});
