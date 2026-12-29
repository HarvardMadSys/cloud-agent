'use client';

import Link from 'next/link';

import { listDay } from '@/components/features/admin/list/listTime';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import type { AccountEntry } from '@/lib/api/accounts';

import { ListedAccountName } from '../accountNames';
import { adminUserHref } from '../adminLinks';
import { DETAIL_LINK } from '../console';
import { settingHref } from '../overview/security';
import { ReadNotice } from '../ReadNotice';
import { Time } from '../shared';
import { accountName, signInLabel } from '../users/naming';

/** When each was made an administrator, by account; null while that is not read. */
type Granted = Record<string, string> | null;

/** The time that `listDay` compares with: a day of another year is written with its year. */
const WITH_YEAR = 0;

function Since({ account, granted }: { account: AccountEntry; granted: Granted }) {
  if (account.admin_by_setting) return <>Always an administrator</>;
  const at = granted?.[account.id];
  if (at) {
    return (
      <>
        Granted <Time value={at}>{listDay(new Date(at), WITH_YEAR)}</Time>
      </>
    );
  }
  return <>{granted ? 'Date not recorded' : 'Date not read'}</>;
}

function Row({ account, granted }: { account: AccountEntry; granted: Granted }) {
  const signIn = signInLabel(account);
  const name = accountName(account);
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 border-b border-border/60 py-2.5 text-sm leading-5 sm:grid-cols-[minmax(0,27fr)_minmax(0,43fr)_11rem]">
      <span className="flex min-w-0 items-center gap-2">
        <ListedAccountName
          account={account}
          href={adminUserHref(account.id)}
          name={<span className="truncate font-medium hover:text-accent">{name ?? signIn}</span>}
        />
        {account.status === 'suspended' && (
          <span className="shrink-0 text-xs text-muted">Suspended</span>
        )}
      </span>
      <span title={signIn} className="hidden truncate text-secondary sm:block">
        {name ? signIn : ''}
      </span>
      <span className="text-right text-secondary">
        <Since account={account} granted={granted} />
      </span>
    </li>
  );
}

/** Those whom the setting keeps come first, then by name. */
function inOrder(accounts: AccountEntry[]): AccountEntry[] {
  const key = (account: AccountEntry) => accountName(account) ?? signInLabel(account);
  return accounts
    .filter((account) => account.status !== 'deleted')
    .sort(
      (one, two) =>
        Number(two.admin_by_setting ?? false) - Number(one.admin_by_setting ?? false) ||
        key(one).localeCompare(key(two), 'en'),
    );
}

export function AdministratorList({
  accounts,
  granted,
  error,
  onRetry,
}: {
  accounts: AccountEntry[] | null;
  granted: Granted;
  error: string | null;
  onRetry: () => void;
}) {
  const listed = accounts && inOrder(accounts);
  return (
    <Section
      title="Administrators"
      about={
        <>
          <p>
            An account whose proven email is in the setting becomes an administrator each time it
            signs in. Remove the address there first to take the access away.
          </p>
          <p>Any other administrator is made, and unmade, on the page of the user.</p>
        </>
      }
      actions={
        <Link
          href={settingHref('accounts.admin_emails')}
          prefetch={false}
          aria-label="Administrator email addresses setting"
          className={`text-sm ${DETAIL_LINK}`}
        >
          Setting
        </Link>
      }
    >
      <ReadNotice
        error={error}
        stale={accounts !== null}
        what="administrators"
        label="Retry the administrators"
        onRetry={onRetry}
        className="py-2"
      />
      {listed && listed.length > 0 && (
        <ul aria-label="Administrators" className="-mt-2">
          {listed.map((account) => (
            <Row key={account.id} account={account} granted={granted} />
          ))}
        </ul>
      )}
      {listed?.length === 0 && (
        <EmptyState className="py-2 text-sm">No account is an administrator.</EmptyState>
      )}
    </Section>
  );
}
