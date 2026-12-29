// How Admin → Users names an account. Its own name comes first; an account
// without one is "Unnamed user", never its bare id, which is no name.

import type { AccountEntry } from '@/lib/api/accounts';
import type { Translator } from '@/lib/i18n/translate';

/** The name the account chose, if it chose one. */
export function accountName(account: AccountEntry): string | null {
  return account.identity?.user_name?.trim() || null;
}

/**
 * How the account signs in: its email, login name or phone, else the email its
 * sign-in provider names. The server's label falls back to the account id when
 * it has none of the first three.
 */
export function signInLabel(account: AccountEntry): string {
  const label = account.identity?.label ?? account.email ?? account.id;
  return label === account.id ? (account.provider_email ?? label) : label;
}

/**
 * The account in a heading or a control's name: how it signs in, which no other
 * account shares; else its own name; else Unnamed user with its id.
 */
export function accountLabel(account: AccountEntry, t: Translator): string {
  const label = signInLabel(account);
  if (label !== account.id) return label;
  return accountName(account) ?? t('adminAccounts.unnamedWithId', { id: account.id });
}
