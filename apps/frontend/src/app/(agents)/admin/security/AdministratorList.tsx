'use client';

import Link from 'next/link';

import { listDay } from '@/components/features/admin/list/listTime';
import { EmptyState } from '@/components/ui/EmptyState';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { Section } from '@/components/ui/Section';
import type { AccountEntry } from '@/lib/api/accounts';

import { ListedAccountName } from '../accountNames';
import { adminUserHref } from '../adminLinks';
import { DETAIL_LINK, LINK_REACH } from '../console';
import { settingHref } from '../overview/security';
import { ReadNotice } from '../ReadNotice';
import type { Administrators, Grants } from '../reads/security';
import { countOf, Time } from '../shared';
import { accountName, signInLabel } from '../users/naming';

/** The time that `listDay` compares with: a day of another year is written with its year. */
const WITH_YEAR = 0;

const SETTING = settingHref('accounts.admin_emails');

const STATE = { active: null, suspended: 'Suspended', deleted: 'Closed' };

function Day({ at }: { at: string }) {
  return <Time value={at}>{listDay(new Date(at), WITH_YEAR)}</Time>;
}

interface Dates {
  /** Null while they are not read. */
  grants: Grants | null;
  failed: boolean;
}

function Since({ account, dates: { grants, failed } }: { account: AccountEntry; dates: Dates }) {
  if (account.admin_by_setting) return <>Always an administrator</>;
  if (!grants) return <>{failed ? 'Date not read' : 'Reading the date…'}</>;
  const at = grants.at[account.id];
  if (at) {
    return (
      <>
        Granted <Day at={at} />
      </>
    );
  }
  if (!grants.before) return <>Date not recorded</>;
  return (
    <>
      Granted before <Day at={grants.before} />
    </>
  );
}

/** What has to happen before the setting makes the account an administrator. */
function whenAdministrator(account: AccountEntry): string {
  if (account.status === 'suspended') return 'Not an administrator while suspended';
  if (account.status === 'deleted') return 'Not an administrator while closed';
  return account.admin_by_setting
    ? 'Administrator at the next sign-in'
    : 'Administrator once its email is confirmed';
}

function Row({ account, dates }: { account: AccountEntry; dates: Dates }) {
  const signIn = signInLabel(account);
  const name = accountName(account);
  const state = STATE[account.status];
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_minmax(0,11rem)] items-center gap-x-4 border-b border-border/60 py-2.5 text-sm leading-5 sm:grid-cols-[minmax(0,27fr)_minmax(0,43fr)_17rem]">
      <span className="flex min-w-0 items-center gap-2">
        <ListedAccountName
          account={account}
          href={adminUserHref(account.id)}
          name={<span className="truncate font-medium hover:text-accent">{name ?? signIn}</span>}
          nameClassName={LINK_REACH}
        />
        {state && <span className="shrink-0 text-xs text-muted">{state}</span>}
      </span>
      <span title={signIn} className="hidden truncate text-secondary sm:block">
        {name ? signIn : ''}
      </span>
      <span className="text-right text-secondary">
        {account.is_admin ? <Since account={account} dates={dates} /> : whenAdministrator(account)}
      </span>
    </li>
  );
}

/** Administrators first, those whom the setting keeps before the others, then by name. */
function inOrder({ accounts, waiting }: Administrators): AccountEntry[] {
  const key = (account: AccountEntry) => accountName(account) ?? signInLabel(account);
  const place = (account: AccountEntry) =>
    account.is_admin ? (account.admin_by_setting ? 0 : 1) : 2;
  return [...accounts.filter((account) => account.status !== 'deleted'), ...waiting].sort(
    (one, two) => place(one) - place(two) || key(one).localeCompare(key(two), 'en'),
  );
}

/** While the control plane is still the one from before, no list: any part of it would mislead. */
function Outdated({ onRetry }: { onRetry: () => void }) {
  return (
    <RetryNotice
      tone="quiet"
      className="py-2 text-sm"
      message="The administrators are listed here once the update of the control plane is finished."
      label="Retry the administrators"
      onRetry={onRetry}
    />
  );
}

function People({ read, dates }: { read: Administrators; dates: Dates }) {
  const listed = inOrder(read);
  return (
    <>
      {listed.length > 0 && (
        <ul aria-label="Administrators" className="-mt-2">
          {listed.map((account) => (
            <Row key={account.id} account={account} dates={dates} />
          ))}
        </ul>
      )}
      {!listed.some((account) => account.is_admin) && (
        <EmptyState className="py-2 text-sm">No account is an administrator.</EmptyState>
      )}
      {read.withoutAccount > 0 && (
        <p className="pt-2.5 text-sm leading-5 text-secondary">
          {countOf(read.withoutAccount, 'address', 'addresses')} in{' '}
          <Link href={SETTING} prefetch={false} className={`${LINK_REACH} ${DETAIL_LINK}`}>
            the setting
          </Link>{' '}
          {read.withoutAccount === 1 ? 'has' : 'have'} no account yet.
        </p>
      )}
    </>
  );
}

export function AdministratorList({
  read,
  grants,
  error,
  onRetry,
  datesError,
  onRetryDates,
}: {
  read: Administrators | 'outdated' | null;
  grants: Grants | null;
  error: string | null;
  onRetry: () => void;
  /** Why the dates could not be read. */
  datesError: string | null;
  onRetryDates: () => void;
}) {
  const people = read === 'outdated' ? null : read;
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
          href={SETTING}
          prefetch={false}
          aria-label="Administrator email addresses setting"
          className={`text-sm ${LINK_REACH} ${DETAIL_LINK}`}
        >
          Setting
        </Link>
      }
    >
      <ReadNotice
        error={error}
        stale={people !== null}
        what="administrators"
        label="Retry the administrators"
        onRetry={onRetry}
        className="py-2"
      />
      {read === null && !error && (
        <p
          role="status"
          className="-mt-2 border-b border-border/60 py-2.5 text-sm leading-5 text-secondary"
        >
          Reading the administrators…
        </p>
      )}
      {read === 'outdated' && !error && <Outdated onRetry={onRetry} />}
      {people && (
        <>
          <ReadNotice
            error={datesError && `The dates could not be read: ${datesError}`}
            stale={grants !== null}
            what="dates"
            label="Retry the dates"
            onRetry={onRetryDates}
            className="py-2"
          />
          <People read={people} dates={{ grants, failed: datesError !== null }} />
        </>
      )}
    </Section>
  );
}
