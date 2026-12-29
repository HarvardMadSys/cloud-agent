import { describe, expect, it } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import type { Translator } from '@/lib/i18n/translate';
import { accountLabel, markedLabel, ownLabel, signInLabel } from './naming';

const t = ((key: string, values?: { id?: string }) =>
  key === 'adminAccounts.unnamedWithId' ? `Unnamed user (${values?.id})` : key) as Translator;

const account = (identity: Partial<NonNullable<AccountEntry['identity']>>): AccountEntry =>
  ({
    id: 'acct-1',
    email: null,
    identity: { user_name: null, label: 'acct-1', ...identity },
  }) as AccountEntry;

describe('accountLabel', () => {
  it('names a named account by its name even when it has no email, login name or phone', () => {
    expect(accountLabel(account({ user_name: 'Ada' }), t)).toBe('Ada');
  });
  it('names an account by how it signs in, which no other account shares', () => {
    expect(accountLabel(account({ user_name: 'Ada', label: 'ada@example.com' }), t)).toBe(
      'ada@example.com',
    );
    expect(accountLabel(account({ label: 'ops' }), t)).toBe('ops');
  });
  it('names an account by the email its provider gave, marked, when it has none of its own', () => {
    const provided = { ...account({}), provider_email: 'ada@example.org' };
    expect(signInLabel(provided)).toBe('ada@example.org (via sign-in provider)');
    expect(ownLabel(provided)).toBe('acct-1');
    const own = { ...account({ label: 'ops' }), provider_email: 'ada@example.org' };
    expect(signInLabel(own)).toBe('ops');
    expect(markedLabel({ id: 'a', label: 'a' })).toBe('a');
  });
  it('says Unnamed user with the id when the account has neither', () => {
    expect(accountLabel(account({}), t)).toBe('Unnamed user (acct-1)');
  });
});
