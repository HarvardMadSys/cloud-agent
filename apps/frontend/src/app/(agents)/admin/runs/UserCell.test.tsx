// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { UserCell } from './UserCell';

afterEach(cleanup);

describe('UserCell', () => {
  it('names the user as every admin page does and narrows the list to them', async () => {
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: '01ALICE', email: 'alice@example.edu' } as AccountEntry],
    });
    const onUser = vi.fn();
    render(<UserCell userId="01ALICE" filtered={undefined} onUser={onUser} />);
    // The ID stands in until the name is known.
    expect(screen.getByRole('button', { name: 'Show only 01ALICE' })).toBeInTheDocument();
    const name = await screen.findByRole('link', { name: 'alice@example.edu' });
    expect(name).toHaveAttribute('href', '/admin/users/01ALICE');
    fireEvent.click(screen.getByRole('button', { name: 'Show only alice@example.edu' }));
    expect(onUser).toHaveBeenCalledWith('01ALICE');
  });

  it('offers no narrowing once the list shows only that user', async () => {
    render(<UserCell userId="01BOB" filtered="01BOB" onUser={vi.fn()} />);
    expect(await screen.findByText('01BOB')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Show only/ })).not.toBeInTheDocument();
  });
});
