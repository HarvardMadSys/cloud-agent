import {
  getAccount,
  listAccountCredentials,
  listMail,
  listOwnedTeams,
  listSignupDomains,
  mailAudience,
  mailDetail,
} from '@/lib/api/accountAdmin';
import { findAccounts } from '@/lib/api/accountLookup';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';

import { namesRead, rememberAccounts } from '../accountNames';
import { adminKept } from '../adminKept';
import { filtersFromQuery } from '../users/filters';
import { orNone } from './orNone';

/** The accounts from `offset` on. `view` is People's query (`queryFromFilters`). */
export const people = adminKept('people', async (signal, view: string, offset: number) => {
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
});
export type PeoplePage = Awaited<ReturnType<typeof people.read>>;

/** One more than the console's search shows, which tells it that there are more. */
export const ACCOUNTS_OFFERED = 7;
export const accountsOffered = adminKept('accounts-offered', async (signal, q: string) => {
  const found = await findAccounts(q, ACCOUNTS_OFFERED, signal);
  rememberAccounts(found.accounts);
  return found;
});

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
export const mailPeople = adminKept('account-mail-audience', () => mailAudience());
/** One message and a page of its people. Null inside where there is no such message. */
export const mailMessage = adminKept(
  'account-mail-message',
  async (signal, id: string, offset: number) => {
    const detail = await orNone(mailDetail(id, offset, signal), null);
    const read_at = Date.now();
    const by = detail?.broadcast.created_by;
    await namesRead([by?.startsWith('admin:') ? by : null]);
    return { detail, read_at };
  },
);
