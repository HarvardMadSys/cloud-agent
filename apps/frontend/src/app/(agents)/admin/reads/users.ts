import {
  getAccount,
  listAccountCredentials,
  listMail,
  listOwnedTeams,
  listSignupDomains,
  mailDetail,
} from '@/lib/api/accountAdmin';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';

import { rememberAccounts } from '../accountNames';
import { adminKept } from '../adminKept';
import { filtersFromQuery } from '../users/filters';
import { orNone } from './orNone';

/** Accounts from `offset` on. `view` is People's query (`queryFromFilters`). */
export async function readPeople(view: string, offset: number, signal: AbortSignal) {
  const { status, state, q, sort, team } = filtersFromQuery(view);
  const filters = { accountStatus: state, q, sort, team };
  const page = await listAccounts(status, offset, signal, filters);
  // The names on every page compare against these, and need no lookup.
  rememberAccounts(page.accounts);
  const read = offset + page.accounts.length;
  return {
    ...page,
    /** Where the rows after these start. */
    next_cursor: page.accounts.length > 0 && read < page.total ? read : null,
    read_at: Date.now(),
  };
}
export type PeoplePage = Awaited<ReturnType<typeof readPeople>>;

/** The first of them. */
export const people = adminKept('people', (signal, view: string) => readPeople(view, 0, signal));

/** Null inside where there is no such account. */
export const account = adminKept(
  'account',
  async (signal, id: string): Promise<{ account: AccountEntry | null }> => ({
    account: await orNone(getAccount(id, signal), null),
  }),
);
export const accountCredentials = adminKept('account-credentials', (signal, id: string) =>
  listAccountCredentials(id, signal),
);
export const accountTeams = adminKept('account-teams', (signal, id: string) =>
  listOwnedTeams(id, signal),
);
export const signupDomains = adminKept('signup-domains', () => listSignupDomains());
/** `read_at` says how old the rows are once a later read fails. */
export const accountMail = adminKept('account-mail', async (_signal, offset: number) => ({
  ...(await listMail(offset)),
  read_at: Date.now(),
}));
/** One message and a page of its people. Null inside where there is no such message. */
export const mailMessage = adminKept(
  'account-mail-message',
  async (signal, id: string, offset: number) => ({
    detail: await orNone(mailDetail(id, offset, signal), null),
    read_at: Date.now(),
  }),
);
