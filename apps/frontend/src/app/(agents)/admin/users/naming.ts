// How Admin → Users names an account. Its own name comes first; an account
// without one is "Unnamed user", never its bare id, which is no name.

import type { AccountEntry } from '@/lib/api/accounts';
import { translate, type Translator } from '@/lib/i18n/translate';

/** The name the account chose, if it chose one. */
export function accountName(account: AccountEntry): string | null {
  return account.identity?.user_name?.trim() || null;
}

const inEnglish: Translator = (key, vars) => translate('en', key, vars);

/**
 * A sign-in label for an administrator to read. Where the server's label is the
 * bare id, the email the account's sign-in provider named stands in for it,
 * marked: it is not proven here, and another account may have the same one.
 */
export function markedLabel(
  account: { id: string; label: string; provider_email?: string | null },
  t: Translator = inEnglish,
): string {
  return account.label === account.id && account.provider_email
    ? t('adminAccounts.viaProvider', { email: account.provider_email })
    : account.label;
}

/** What the account signs in with, else its id: what an administrator types to confirm. */
export function ownLabel(account: AccountEntry): string {
  return account.identity?.label ?? account.email ?? account.id;
}

/**
 * How the account signs in: its email, login name or phone, else its sign-in
 * provider's email, marked, else its id. English unless given a translator.
 */
export function signInLabel(account: AccountEntry, t?: Translator): string {
  return markedLabel(
    { id: account.id, label: ownLabel(account), provider_email: account.provider_email },
    t,
  );
}

/**
 * The account in a heading or a control's name: how it signs in; else its own name;
 * else Unnamed user with its id.
 */
export function accountLabel(account: AccountEntry, t: Translator): string {
  const label = signInLabel(account, t);
  if (label !== account.id) return label;
  return accountName(account) ?? t('adminAccounts.unnamedWithId', { id: account.id });
}
