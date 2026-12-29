// What an administrator may do to one account, and the words for it. The console calls the stored
// `delete` Close account and `resume` Reopen account; erasing a closed account is the only
// permanent delete.
import type { AccountAction, AccountEntry } from '@/lib/api/accounts';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { isVerified } from './accountStates';

export const LABELS: Record<AccountAction, TranslationKey> = {
  approve: 'adminAccounts.action.approve',
  reject: 'adminAccounts.action.reject',
  revoke: 'adminAccounts.action.revoke',
  suspend: 'adminAccounts.action.suspend',
  restore: 'adminAccounts.action.restore',
  grant_admin: 'adminAccounts.action.grantAdmin',
  revoke_admin: 'adminAccounts.action.revokeAdmin',
  delete: 'adminAccounts.action.delete',
  resume: 'adminAccounts.action.resume',
};

/** What is said once it is done, with the account named: the page may have moved on by then. */
export const DONE: Record<AccountAction, TranslationKey> = {
  approve: 'adminAccounts.done.approve',
  reject: 'adminAccounts.done.reject',
  revoke: 'adminAccounts.done.revoke',
  suspend: 'adminAccounts.done.suspend',
  restore: 'adminAccounts.done.restore',
  grant_admin: 'adminAccounts.done.grantAdmin',
  revoke_admin: 'adminAccounts.done.revokeAdmin',
  delete: 'adminAccounts.done.delete',
  resume: 'adminAccounts.done.resume',
};

const EXPLANATIONS: Record<AccountAction, TranslationKey> = {
  approve: 'adminAccounts.explain.approve',
  reject: 'adminAccounts.explain.reject',
  revoke: 'adminAccounts.explain.revoke',
  suspend: 'adminAccounts.explain.suspend',
  restore: 'adminAccounts.explain.restore',
  grant_admin: 'adminAccounts.explain.grantAdmin',
  revoke_admin: 'adminAccounts.explain.revokeAdmin',
  delete: 'adminAccounts.explain.delete',
  resume: 'adminAccounts.explain.resume',
};

// The addresses under Always administrators (Admin → Settings → Accounts) make a listed,
// proven address administrator again at sign-in, so the service refuses to
// withdraw what the list would hand back; the address leaves the list first.
const UNDONE_BY_ADMIN_LIST: ReadonlySet<AccountAction> = new Set([
  'revoke',
  'reject',
  'revoke_admin',
]);

export function explanation(action: AccountAction, t: Translator): string {
  const listed = UNDONE_BY_ADMIN_LIST.has(action) ? ` ${t('adminAccounts.explain.listed')}` : '';
  return `${t(EXPLANATIONS[action])}${listed}`;
}

/** Those that take something from the account. Their button is red. */
export const TAKES_AWAY: ReadonlySet<AccountAction> = new Set([
  'reject',
  'revoke',
  'revoke_admin',
  'suspend',
  'delete',
]);

/** Those whose reason the account's owner is shown. */
export const GIVES_REASON: ReadonlySet<AccountAction> = new Set(['reject', 'revoke']);

export function actionsFor(account: AccountEntry): AccountAction[] {
  if (account.status === 'deleted') return account.erased_at ? [] : ['resume'];
  if (account.status === 'suspended') return ['restore', 'delete'];
  const actions: AccountAction[] = [];
  if (isVerified(account) && account.waitlist.status !== 'approved') actions.push('approve');
  if (account.waitlist.status === 'pending') actions.push('reject');
  if (account.waitlist.status === 'approved')
    actions.push('revoke', account.is_admin ? 'revoke_admin' : 'grant_admin');
  actions.push('suspend', 'delete');
  return actions;
}

/** Whether its application waits for a decision, which a suspended or closed account's does not. */
export const toDecide = (account: AccountEntry) => actionsFor(account).includes('reject');

export const mayErase = (account: AccountEntry) =>
  account.status === 'deleted' && !account.erased_at;
