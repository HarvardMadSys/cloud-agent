// What an administrator may do to one account, and the words for it. The console calls the stored
// `delete` Close account and `resume` Reopen account; erasing a closed account is the only
// permanent delete.
import type { AccountAction, AccountEntry } from '@/lib/api/accounts';
import type { TranslationKey } from '@/lib/i18n/translate';
import { isVerified, isWaiting } from './accountStates';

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

/** What the question says that it does. */
export const EXPLANATIONS: Record<AccountAction, TranslationKey> = {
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

// What the service refuses whatever the account's state: taking away one's own access, and taking
// from an address under Always administrators (Settings) what its next sign-in would give back.
const NOT_ONE_S_OWN: ReadonlySet<AccountAction> = new Set([
  'revoke',
  'revoke_admin',
  'suspend',
  'delete',
]);
const GIVEN_BACK: ReadonlySet<AccountAction> = new Set(['revoke', 'reject', 'revoke_admin']);

/** What fits the account's state. */
function fitting(account: AccountEntry): AccountAction[] {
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

/** What may be done to the account, which is the administrator's `own` or somebody else's. */
export const actionsFor = (account: AccountEntry, own = false): AccountAction[] =>
  fitting(account).filter(
    (action) =>
      !(own && NOT_ONE_S_OWN.has(action)) && !(account.admin_by_setting && GIVEN_BACK.has(action)),
  );

/** Why an action that fits the account's state is not offered, or null where all of them are. */
export function whyFewer(account: AccountEntry, own: boolean): TranslationKey | null {
  const actions = fitting(account);
  if (own && actions.some((action) => NOT_ONE_S_OWN.has(action))) return 'adminAccounts.fewer.own';
  if (account.admin_by_setting && actions.some((action) => GIVEN_BACK.has(action)))
    return 'adminAccounts.fewer.listed';
  return null;
}

/** Whether its application waits for a decision, which a suspended or closed account's does not. */
export const toDecide = (account: AccountEntry) =>
  account.status === 'active' && isWaiting(account);

export const mayErase = (account: AccountEntry) =>
  account.status === 'deleted' && !account.erased_at;
