'use client';
// What the page of one user says about the account: its states at the head, its application while
// that waits, and who it is.
import type { ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AccountEntry, AccountTeam } from '@/lib/api/accounts';
import type { SignupDomains } from '@/lib/api/accountAdmin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { CopyId } from '../AccountCard';
import { useAdminView } from '../adminKept';
import { EMPTY_VALUE } from '../console';
import { signupDomains } from '../reads/users';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import {
  AccountState,
  endedWithAccount,
  isVerified,
  isWaiting,
  TeamLink,
  teamRole,
  timeWaited,
} from './accountStates';
import { decidedBefore, DecidedBy } from './AccountHistory';
import { whyFewer } from './decisions';
import { ListedDay, ListedTime } from './ListedTime';
import { signInLabel } from './naming';
import { SameNameNotice } from './SameNameNotice';

const ACCESS: Record<AccountEntry['waitlist']['status'], [TranslationKey, StatusTone]> = {
  pending: ['adminAccounts.access.pending', 'warning'],
  approved: ['adminAccounts.access.approved', 'success'],
  rejected: ['adminAccounts.access.rejected', 'neutral'],
  revoked: ['adminAccounts.access.revoked', 'neutral'],
  not_applied: ['adminAccounts.access.notApplied', 'neutral'],
};

/** Under the title: what keeps the account from Agent, if anything does, and how it signs in. */
export function AccountHead({ account, own }: { account: AccountEntry; own: boolean }) {
  const t = useT();
  const { status } = account.waitlist;
  const [label, tone] = Object.hasOwn(ACCESS, status) ? ACCESS[status] : [null, 'neutral' as const];
  const signsIn = signInLabel(account);
  const fewer = whyFewer(account, own);
  return (
    <div className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm leading-5">
      {account.status !== 'active' && <AccountState account={account} />}
      <span className="inline-flex items-baseline gap-x-1 empty:hidden">
        {!endedWithAccount(account) && (
          <StatusText tone={tone}>{label ? t(label) : status}</StatusText>
        )}
        {fewer && (
          <About
            name={t('adminAccounts.column.access')}
            className="-my-1 self-center [@media(pointer:coarse)]:-mx-2"
          >
            {t(fewer)}
          </About>
        )}
      </span>
      {signsIn !== account.id && (
        <span className="text-secondary [overflow-wrap:anywhere]">{signsIn}</span>
      )}
    </div>
  );
}

function Verification({ account }: { account: AccountEntry }) {
  const t = useT();
  return isVerified(account) ? (
    t('adminAccounts.identityVerified')
  ) : (
    <span className="text-status-warning">{t('adminAccounts.emailUnverified')}</span>
  );
}

/** Whether the list has a domain. A wildcard entry has the domains under it, and not itself. */
export function onDomainList(domain: string, entries: SignupDomains['domains']): boolean {
  return entries.some((entry) =>
    entry.is_wildcard ? domain.endsWith(`.${entry.domain}`) : domain === entry.domain,
  );
}

function Domain({ domain, onDenied }: { domain: string; onDenied: () => void }) {
  const t = useT();
  // Where the list cannot be read, or is empty, there is only the domain to say.
  const { data, loading } = useAdminRead(useAdminView(signupDomains), 0, onDenied);
  const entries = data?.domains;
  return (
    <>
      <span className="[overflow-wrap:anywhere]">{domain}</span>{' '}
      {loading && !data ? <Bone className="inline-block h-2.5 w-28 align-middle" /> : null}
      {entries?.length ? (
        <span className="text-muted">
          {t(
            onDomainList(domain, entries)
              ? 'adminAccounts.application.onList'
              : 'adminAccounts.application.notOnList',
          )}
        </span>
      ) : null}
    </>
  );
}

const emailOf = (account: AccountEntry) => account.email ?? account.identity?.email ?? null;

/** What there is to decide an application by. */
export function Application({
  account,
  onDenied,
}: {
  account: AccountEntry;
  onDenied: () => void;
}) {
  const { locale, t } = useLocale();
  if (!isWaiting(account)) return null;
  const { purpose, submitted_at: sent } = account.waitlist;
  const domain = emailOf(account)?.split('@').at(-1)?.toLowerCase();
  return (
    <Section title={t('adminAccounts.application.title')}>
      <Facts look="columns">
        <Fact label={t('adminAccounts.application.applied')}>
          <Time value={sent ?? account.created_at} locale={locale}>
            {t('adminAccounts.application.ago', { waited: timeWaited(account, t) })}
          </Time>
        </Fact>
        <Fact label={t('adminAccounts.fact.verification')}>
          <Verification account={account} />
        </Fact>
        <Fact label={t('adminAccounts.application.reason')}>
          {purpose ? (
            <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{purpose}</span>
          ) : (
            <span className={EMPTY_VALUE}>{t('adminAccounts.none')}</span>
          )}
        </Fact>
        {domain && (
          <Fact label={t('adminAccounts.application.domain')}>
            <Domain domain={domain} onDenied={onDenied} />
          </Fact>
        )}
        {decidedBefore(account) && (
          <Fact label={t('adminAccounts.history.before')}>
            <DecidedBy account={account} />
          </Fact>
        )}
      </Facts>
      <div className="mt-3 empty:hidden">
        <SameNameNotice account={account} />
      </div>
    </Section>
  );
}

/** Every team of the account, with its role where it is more than a member. */
function Teams({ teams }: { teams: AccountTeam[] }) {
  const t = useT();
  if (teams.length === 0) return <span className={EMPTY_VALUE}>{t('adminAccounts.noTeams')}</span>;
  return (
    <ul className="space-y-1">
      {teams.map((team) => (
        <li key={team.id}>
          <TeamLink team={team} className="[overflow-wrap:anywhere]" />{' '}
          <span className="text-xs text-muted">{teamRole(team, t)}</span>
        </li>
      ))}
    </ul>
  );
}

function When({ value, never }: { value: string | null | undefined; never: TranslationKey }) {
  const t = useT();
  if (!value) return <span className={EMPTY_VALUE}>{t(never)}</span>;
  return <ListedTime value={value} />;
}

export function AccountFacts({ account }: { account: AccountEntry }) {
  const t = useT();
  const { identity } = account;
  const known = (
    [
      ['adminAccounts.fact.email', emailOf(account)],
      ['adminAccounts.fact.username', identity?.login_name],
      ['adminAccounts.fact.phone', identity?.phone],
    ] satisfies [TranslationKey, ReactNode][]
  ).filter(([, value]) => value);
  return (
    <Section title={t('adminAccounts.heading.account')}>
      <Facts>
        {known.map(([label, value]) => (
          <Fact key={label} label={t(label)}>
            <span className="[overflow-wrap:anywhere]">{value}</span>
          </Fact>
        ))}
        <Fact label={t('adminAccounts.fact.verification')}>
          <Verification account={account} />
        </Fact>
        <Fact label={t('adminAccounts.column.teams')}>
          <Teams teams={account.teams ?? []} />
        </Fact>
        <Fact label={t('adminAccounts.column.joined')}>
          <ListedDay value={account.created_at} />
        </Fact>
        <Fact label={t('adminAccounts.column.lastSignIn')}>
          <When value={account.last_login_at} never="adminAccounts.never" />
        </Fact>
        <Fact
          label={
            <span className="inline-flex items-center gap-1">
              {t('adminAccounts.column.lastActive')}
              <About
                name={t('adminAccounts.column.lastActive')}
                className="-my-1 [@media(pointer:coarse)]:-ml-2"
              >
                {t('adminAccounts.lastActiveHint')}
              </About>
            </span>
          }
        >
          <When value={account.last_active_at} never="adminAccounts.neverActive" />
        </Fact>
        <Fact label={t('adminAccounts.fact.accountId')}>
          <span className="text-xs">
            <CopyId id={account.id} t={t} beside />
          </span>
        </Fact>
      </Facts>
    </Section>
  );
}
