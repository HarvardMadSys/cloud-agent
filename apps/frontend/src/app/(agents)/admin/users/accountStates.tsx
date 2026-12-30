'use client';
// An account's access, its own state and its teams, as the list and the account's page say them.
import Link from 'next/link';
import { fullDay } from '@/components/features/admin/dates';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AccountEntry, AccountTeam } from '@/lib/api/accounts';
import { LOCALE_HTML_LANG, type Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { cachedListFormat } from '@/lib/intlCache';
import { STATES, stateLabel } from './options';

/** Waiting is the one that asks for something, so it alone has a dot. */
const ACCESS: Record<AccountEntry['waitlist']['status'], TranslationKey> = {
  pending: 'adminAccounts.count.waiting',
  approved: 'adminAccounts.count.approved',
  rejected: 'adminAccounts.filter.rejected',
  revoked: 'adminAccounts.count.withdrawn',
  not_applied: 'adminAccounts.filter.notApplied',
};

export const isWaiting = (account: AccountEntry) => account.waitlist.status === 'pending';

/**
 * Whether its approved access went as it was suspended or closed. The service keeps that as
 * withdrawn; to an administrator, access is withdrawn only from an account that is still active.
 */
export const endedWithAccount = ({ status, waitlist }: AccountEntry) =>
  status !== 'active' && waitlist.status === 'revoked';

export const isVerified = (account: AccountEntry) =>
  account.identity?.identity_verified ?? account.email_verified;

/** When the application waiting was sent: an account without the day, when it was made. */
const waitingSince = (account: AccountEntry) => account.waitlist.submitted_at ?? account.created_at;

const HOUR_MS = 60 * 60 * 1000;

/** How long an application has waited: in whole hours, and from a day on in whole days. */
export function timeWaited(account: AccountEntry, t: Translator, now = Date.now()): string {
  const hours = Math.floor((now - Date.parse(waitingSince(account))) / HOUR_MS);
  if (hours < 1) return t('adminAccounts.waitedUnderAnHour');
  if (hours < 24)
    return t(hours === 1 ? 'adminAccounts.waitedHoursOne' : 'adminAccounts.waitedHours', {
      count: hours,
    });
  const days = Math.floor(hours / 24);
  return t(days === 1 ? 'adminAccounts.waitedOne' : 'adminAccounts.waited', { count: days });
}

function Waited({ account }: { account: AccountEntry }) {
  const { locale, t } = useLocale();
  const sent = fullDay(new Date(waitingSince(account)), locale);
  return (
    <span
      title={t('adminAccounts.waitingSince', { date: sent })}
      className="shrink-0 text-xs tabular-nums text-muted"
    >
      {timeWaited(account, t)}
    </span>
  );
}

function State({ tone, children }: { tone?: StatusTone; children: string }) {
  if (tone) return <StatusText tone={tone}>{children}</StatusText>;
  return <span>{children}</span>;
}

/** The access its application has led to, and for one waiting, for how long. */
export function AccessState({ account }: { account: AccountEntry }) {
  const t = useT();
  const { status } = account.waitlist;
  // Why it has none is its own state, which stands beside this.
  if (endedWithAccount(account))
    return <span className="text-muted">{t('adminAccounts.none')}</span>;
  const label = Object.hasOwn(ACCESS, status) ? t(ACCESS[status]) : status;
  if (!isWaiting(account)) return <State>{label}</State>;
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-2.5">
      <State tone="warning">{label}</State>
      <Waited account={account} />
    </span>
  );
}

/** All that a page says of an account's access in one line of text: `Suspended and Approved`. */
export function standing(account: AccountEntry, t: Translator, locale: Locale): string {
  if (account.erased_at) return t('adminAccounts.identity.erased');
  const { status } = account.waitlist;
  const parts = [
    account.status !== 'active' && stateLabel(STATES, account.status, t),
    !endedWithAccount(account) && (Object.hasOwn(ACCESS, status) ? t(ACCESS[status]) : status),
    account.is_admin && t('adminAccounts.adminBadge'),
  ].filter((part) => part !== false);
  return cachedListFormat(LOCALE_HTML_LANG[locale], 'and', { type: 'conjunction' }).format(parts);
}

/** The account's own state. Active is the normal one; a closed one is quiet. */
export function AccountState({ account }: { account: AccountEntry }) {
  const t = useT();
  const label = stateLabel(STATES, account.status, t);
  if (account.status === 'deleted') return <span className="text-muted">{label}</span>;
  return <State tone={account.status === 'suspended' ? 'warning' : undefined}>{label}</State>;
}

/** Where there is room for one of the two: what keeps the account from Agent, if anything does. */
export function MainState({ account }: { account: AccountEntry }) {
  if (account.status !== 'active') return <AccountState account={account} />;
  if (account.waitlist.status === 'approved') return null;
  return <AccessState account={account} />;
}

const TEAM_ROLES: Partial<Record<AccountTeam['role'], TranslationKey>> = {
  owner: 'adminAccounts.team.owner',
  admin: 'adminAccounts.team.admin',
};

/** The role in a team, for one that is more than a member. */
export function teamRole(team: AccountTeam, t: Translator): string | null {
  const role = TEAM_ROLES[team.role];
  return role ? t(role) : null;
}

/** A team by its name, and in brackets the role of its owner or administrator. */
export function teamWithRole(team: AccountTeam, t: Translator): string {
  const role = teamRole(team, t);
  return role ? `${team.name} (${role})` : team.name;
}

/** A team of the account, which opens the team. The role is in its name for a screen reader. */
export function TeamLink({ team, className = '' }: { team: AccountTeam; className?: string }) {
  const t = useT();
  return (
    <Link
      href={`/admin/users/teams/${encodeURIComponent(team.id)}`}
      aria-label={teamWithRole(team, t)}
      title={teamWithRole(team, t)}
      className={`ui-focus-ring rounded text-foreground hover:underline ${className}`}
    >
      {team.name}
    </Link>
  );
}

/**
 * The account's own page. `from` is the query of the People view it is opened from, which its way
 * back returns to.
 */
export function accountPage(account: Pick<AccountEntry, 'id'>, from = ''): string {
  const page = `/admin/users/${encodeURIComponent(account.id)}`;
  return from ? `${page}?${new URLSearchParams({ from })}` : page;
}
