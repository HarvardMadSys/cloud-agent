import {
  getAccount,
  listAccountCredentials,
  listMail,
  listOwnedTeams,
  listSignupDomains,
} from '@/lib/api/accountAdmin';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';

import { rememberAccounts } from '../accountNames';
import { adminKept } from '../adminKept';
import { filtersFromQuery } from '../users/filters';
import { orNone } from './orNone';

export type PeoplePage = Awaited<ReturnType<typeof listAccounts>>;
/** `view` is People's query (`queryFromFilters`). */
export const people = adminKept('people', async (signal, view: string, offset: number) => {
  const { status, state, q, sort, team } = filtersFromQuery(view);
  const filters = { accountStatus: state, q, sort, team };
  const page = await listAccounts(status, offset, signal, filters);
  // The names on every page compare against these, and need no lookup.
  rememberAccounts(page.accounts);
  return page;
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
export const accountMail = adminKept('account-mail', (_signal, offset: number) => listMail(offset));
