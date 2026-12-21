// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { UserCell } from './UserCell';

afterEach(cleanup);

describe('UserCell', () => {
  it('names the user as People does and narrows the list to them', async () => {
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [{ id: '01ALICE', email: 'alice@example.edu' } as AccountEntry],
    });
    const onUser = vi.fn();
    render(<UserCell userId="01ALICE" filtered={undefined} onUser={onUser} />);
    // The ID shows until the name is known.
    expect(screen.getByRole('button', { name: 'Show only 01ALICE' })).toBeInTheDocument();
    const button = await screen.findByRole('button', { name: 'Show only alice@example.edu' });
    expect(button).toHaveAttribute('title', 'Show only alice@example.edu · 01ALICE');
    fireEvent.click(button);
    expect(onUser).toHaveBeenCalledWith('01ALICE');
  });

  it('is plain text once the list shows only that user', async () => {
    render(<UserCell userId="01BOB" filtered="01BOB" onUser={vi.fn()} />);
    expect(screen.getByText('01BOB')).toHaveAttribute('title', '01BOB');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
