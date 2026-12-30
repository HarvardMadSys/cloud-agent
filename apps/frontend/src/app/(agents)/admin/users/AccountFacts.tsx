'use client';
// One account in full, on its own page: who it is and how it came in, its states, its teams and
// its days.
import type { ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { About } from '@/components/ui/About';
import { Fact, Facts } from '@/components/ui/Facts';
import type { AccountEntry, AccountTeam } from '@/lib/api/accounts';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { AccountName } from '../accountNames';
import { EMPTY_VALUE } from '../console';
import { Time } from '../shared';
import {
  AccessState,
  AccountState,
  isVerified,
  TeamLink,
  teamRole,
  teamWithRole,
} from './accountStates';

/**
 * Who decided the application, as every admin page names an account when it
 * is an administrator (an `admin:<id>` actor), else as recorded; and on the
 * line under it, the day.
 */
function ReviewedBy({ account }: { account: AccountEntry }) {
  const { locale } = useLocale();
  const actor = account.reviewed_by;
  const at = account.waitlist.reviewed_at;
  if (!actor) return null;
  return (
    <>
      {actor.startsWith('admin:') ? <AccountName id={actor} localized /> : actor}
      {at && <Time value={at} locale={locale} form="day" className="block text-muted" />}
    </>
  );
}

function teamList(account: AccountEntry, t: Translator): string {
  return (account.teams ?? []).map((team) => teamWithRole(team, t)).join(', ');
}

/** Who the account is and how it came in, in full: what its row leaves out. */
export function AccountFacts({ account }: { account: AccountEntry }) {
  const { t } = useLocale();
  const identity = account.identity;
  const facts = (
    [
      ['adminAccounts.fact.email', account.email ?? identity?.email ?? ''],
      ['adminAccounts.fact.username', identity?.login_name ?? ''],
      ['adminAccounts.fact.phone', identity?.phone ?? ''],
      [
        'adminAccounts.fact.verification',
        t(isVerified(account) ? 'adminAccounts.identityVerified' : 'adminAccounts.emailUnverified'),
      ],
      ['adminAccounts.fact.reviewed', account.reviewed_by ? <ReviewedBy account={account} /> : ''],
      ['adminAccounts.fact.accountId', account.id],
    ] as [TranslationKey, ReactNode][]
  ).filter(([, value]) => value);
  const notes = (
    [
      ['adminAccounts.fact.teams', teamList(account, t)],
      ['adminAccounts.fact.purpose', account.waitlist.purpose ?? ''],
      ['adminAccounts.fact.reason', account.waitlist.review_reason ?? ''],
    ] as [TranslationKey, string][]
  ).filter(([, value]) => value);
  return (
    <Facts>
      {facts.map(([label, value]) => (
        <Fact key={label} label={t(label)}>
          {value}
        </Fact>
      ))}
      {notes.map(([label, value]) => (
        <Fact key={label} label={t(label)}>
          <span className="whitespace-pre-wrap">{value}</span>
        </Fact>
      ))}
    </Facts>
  );
}

/**
 * An account's access and its own state, for the head of its page, each with
 * the name of the column that holds it in People.
 */
export function AccountStates({ account }: { account: AccountEntry }) {
  const t = useT();
  return (
    <Facts look="inline" className="text-sm leading-5">
      <Fact label={t('adminAccounts.column.access')}>
        <AccessState account={account} />
      </Fact>
      <Fact label={t('adminAccounts.column.account')}>
        <AccountState account={account} />
      </Fact>
    </Facts>
  );
}

/** A day, or "Never" set quietly when there is none. */
function Day({ value, never }: { value: string | null | undefined; never: TranslationKey }) {
  const { locale, t } = useLocale();
  if (!value) return <span className={EMPTY_VALUE}>{t(never)}</span>;
  return <Time value={value} locale={locale} form="day" />;
}

/** Every team of the account, with its role where it is more than a member. */
function Teams({ teams }: { teams: AccountTeam[] }) {
  const t = useT();
  if (teams.length === 0) return <span className="text-muted">{t('adminAccounts.noTeams')}</span>;
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-1">
      {teams.map((team) => (
        <li key={team.id} className="inline-flex min-w-0 items-baseline gap-1.5">
          <TeamLink team={team} className="break-words" />
          <span className="shrink-0 text-xs text-secondary">{teamRole(team, t)}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * What an account's row says beside its states, for its own page: its teams
 * and its days. What Last active counts is behind an (i), which touch and
 * keyboard reach as well as the pointer.
 */
export function AccountSummary({ account }: { account: AccountEntry }) {
  const t = useT();
  return (
    <Facts look="columns">
      <Fact label={t('adminAccounts.column.teams')}>
        <Teams teams={account.teams ?? []} />
      </Fact>
      <Fact label={t('adminAccounts.column.lastSignIn')}>
        <span className="tabular-nums">
          <Day value={account.last_login_at} never="adminAccounts.never" />
        </span>
      </Fact>
      <Fact
        label={
          <span className="inline-flex items-center gap-1">
            {t('adminAccounts.column.lastActive')}
            <About name={t('adminAccounts.column.lastActive')}>
              {t('adminAccounts.lastActiveHint')}
            </About>
          </span>
        }
      >
        <span className="tabular-nums">
          <Day value={account.last_active_at} never="adminAccounts.neverActive" />
        </span>
      </Fact>
      <Fact label={t('adminAccounts.column.joined')}>
        <span className="tabular-nums">
          <Day value={account.created_at} never="adminAccounts.never" />
        </span>
      </Fact>
    </Facts>
  );
}
