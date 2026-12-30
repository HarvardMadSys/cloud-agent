// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import type { AdminAuditActor } from '@/lib/api/admin';
import { accountIdentity } from '@/test/accounts';
import { deferred } from '@/test/deferred';

import { resetAccountNames } from '../accountNames';
import { ActorInWords } from './ActorInWords';
import { AuditActor } from './AuditActor';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'acct-me' }));

const lookup = vi.mocked(lookupAccounts);
/** Named after the entry was written, which has the login of that day. */
const ADA = {
  id: 'acct-ada',
  status: 'active',
  identity: accountIdentity({ user_name: 'Ada Marsh', label: 'ada.marsh@example.edu' }),
} as AccountEntry;
const by = (over: Partial<AdminAuditActor> = {}): AdminAuditActor => ({
  actor_type: 'admin',
  actor_id: 'admin:acct-ada',
  actor_account_id: 'acct-ada',
  actor_label: 'ada.marsh',
  actor_deleted: false,
  actor_erased: false,
  actor_token: null,
  ...over,
});
const outline = () => document.querySelector('[class*="animate-pulse"]');

afterEach(() => {
  cleanup();
  resetAccountNames();
  lookup.mockReset().mockResolvedValue({ accounts: [] });
});

describe('who did something, in words', () => {
  it('is the name that the Audit log has, and under the pointer the whole email', async () => {
    lookup.mockResolvedValue({ accounts: [ADA] });
    render(
      <>
        <ActorInWords by={by()} />
        <AuditActor actor={by()} currentUserId="acct-me" />
      </>,
    );
    const [inWords, inTheLog] = await screen.findAllByText('Ada Marsh');
    expect(inWords).toHaveAttribute('title', 'Ada Marsh, ada.marsh@example.edu (acct-ada)');
    expect(inTheLog).toBeVisible();
    expect(screen.queryByText('ada.marsh')).not.toBeInTheDocument();
  });

  it('has an outline while the name is read, and no other name before it', async () => {
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    lookup.mockReturnValue(answer.promise);
    render(<ActorInWords by={by()} />);
    expect(outline()).not.toBeNull();
    await act(async () => answer.resolve({ accounts: [ADA] }));
    expect(outline()).toBeNull();
    expect(screen.getByText('Ada Marsh')).toBeVisible();
  });

  it('is the recorded login where the name cannot be read, or the account is gone', async () => {
    lookup.mockRejectedValueOnce(new Error('offline'));
    render(<ActorInWords by={by({ actor_deleted: true })} />);
    await act(async () => {});
    expect(outline()).toBeNull();
    expect(screen.getByText('ada.marsh, since closed')).toBeVisible();
  });

  it('is You, at once, and you within a sentence', () => {
    const me = by({ actor_id: 'admin:acct-me', actor_account_id: 'acct-me' });
    const { container } = render(
      <>
        <ActorInWords by={me} /> by <ActorInWords by={me} inLine />
      </>,
    );
    expect(container).toHaveTextContent('You by you');
    expect(outline()).toBeNull();
  });

  it('keeps room for a name that is read, before and after, and none for one that is known', async () => {
    lookup.mockResolvedValue({ accounts: [ADA] });
    const me = by({ actor_id: 'admin:acct-me', actor_account_id: 'acct-me' });
    const { container } = render(
      <>
        <ActorInWords by={by()} room="w-28" />
        <ActorInWords by={me} room="w-28" />
      </>,
    );
    const [theirs, mine] = container.children;
    expect(outline()).not.toBeNull();
    expect(theirs).toHaveClass('w-28');
    expect(await screen.findByText('Ada Marsh')).toHaveClass('w-28');
    expect(mine).not.toHaveClass('w-28');
  });

  it('marks access that belongs to no account, and looks nobody up for it', () => {
    const nobody = { actor_id: 'admin-token', actor_account_id: null, actor_label: null };
    render(<ActorInWords by={by({ actor_type: 'break_glass', ...nobody })} />);
    expect(screen.getByText('Shared recovery token')).toHaveClass('text-status-error');
    expect(lookup).not.toHaveBeenCalled();
  });
});
