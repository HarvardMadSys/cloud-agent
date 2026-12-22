'use client';

// Admin → Users → People: one row per account, as HybridInference's users
// table. The identity column stays in view when the table scrolls sideways,
// and its chevron (or a click anywhere else on the row) opens the rest of the
// account, and its decisions and records, under the row. Its name opens the
// same on the account's own page, an address an administrator can share, which
// goes back to the view it was opened from. An application waiting says for how
// long and offers Review; a team opens that team.

import Link from 'next/link';
import { Fragment, type MouseEvent, type ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { Tooltip } from '@/components/ui/Tooltip';
import type { AccountEntry, AccountTeam } from '@/lib/api/accounts';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { dateTime, Time } from '../shared';
import type { Density } from './density';
import { accountLabel, accountName, signInLabel } from './naming';
import { FILTERS, STATES, stateLabel } from './options';
import { SideScroll } from './SideScroll';
import { AccountName, ListedAccountName } from '../accountNames';

/**
 * The columns after the user's. One whose value needs explaining says what it
 * counts on hover and on keyboard focus, and to a screen reader.
 */
const COLUMNS: { label: TranslationKey; hint?: TranslationKey }[] = [
  { label: 'adminAccounts.column.access' },
  { label: 'adminAccounts.column.account' },
  { label: 'adminAccounts.column.teams' },
  { label: 'adminAccounts.column.lastSignIn' },
  { label: 'adminAccounts.column.lastActive', hint: 'adminAccounts.lastActiveHint' },
  { label: 'adminAccounts.column.joined' },
];
const TEAM_ROLES: Partial<Record<AccountTeam['role'], TranslationKey>> = {
  owner: 'adminAccounts.team.owner',
  admin: 'adminAccounts.team.admin',
};

type Tone = 'info' | 'warning' | 'error' | 'neutral';
/** A pill per tone, over the theme's status colors so dark mode follows. */
const PILLS: Record<Tone, { pill: string; dot: string }> = {
  info: { pill: 'bg-status-info/10 text-status-info ring-status-info/25', dot: 'bg-status-info' },
  warning: {
    pill: 'bg-status-warning/10 text-status-warning ring-status-warning/25',
    dot: 'bg-status-warning',
  },
  error: {
    pill: 'bg-status-error/10 text-status-error ring-status-error/25',
    dot: 'bg-status-error',
  },
  neutral: { pill: 'bg-surface-muted text-muted ring-border', dot: 'bg-border-strong' },
};
/**
 * The access an application has led to. Approved is the normal state and stays
 * plain; the others are pills, waiting the one that asks for something.
 */
const ACCESS_TONES: Partial<Record<string, Tone>> = {
  pending: 'info',
  rejected: 'error',
  revoked: 'error',
  not_applied: 'neutral',
};
/** The account's own state; active is the normal one and stays plain. */
const STATE_TONES: Partial<Record<string, Tone>> = {
  suspended: 'warning',
  deleted: 'neutral',
};
/**
 * The interactive parts of a row, whose clicks are their own and not the
 * row's, and the account's card, which opens over the row.
 */
const OWN_CLICKS =
  'a, button, input, textarea, select, label, [role="combobox"], [data-account-card]';
const CELL = 'whitespace-nowrap px-2.5 py-1.5';
const DATE = `${CELL} text-[12px] tabular-nums text-muted`;

/**
 * A day in the administrator's language, as the words around it are, not the
 * browser's, with its exact local time and UTC on hover.
 */
function date(value: string | null | undefined, t: Translator, locale: Locale): ReactNode {
  return value ? <Time value={value} locale={locale} form="day" /> : t('adminAccounts.never');
}

/** The day the account last did something recorded, by the same rule as its other days. */
function lastActive(account: AccountEntry, t: Translator, locale: Locale): ReactNode {
  return account.last_active_at
    ? date(account.last_active_at, t, locale)
    : t('adminAccounts.neverActive');
}

const DAY_MS = 24 * 60 * 60 * 1000;

/** When the application waiting was sent: an account without the day, when it was made. */
function waitingSince(account: AccountEntry): string {
  return account.waitlist.submitted_at ?? account.created_at;
}

/** Whole days an application has waited for review, counted from when it was sent. */
export function daysWaiting(account: AccountEntry, now: number = Date.now()): number {
  return Math.max(0, Math.floor((now - Date.parse(waitingSince(account))) / DAY_MS));
}

/**
 * The account's own page, which shows what its row opens under it. `from` is
 * the query of the People view it is opened from, which its Back and Close
 * return to.
 */
export function accountPage(account: Pick<AccountEntry, 'id'>, from = ''): string {
  const page = `/admin/users/${encodeURIComponent(account.id)}`;
  return from ? `${page}?${new URLSearchParams({ from })}` : page;
}

function verified(account: AccountEntry): boolean {
  return account.identity?.identity_verified ?? account.email_verified;
}

function waiting(account: AccountEntry): boolean {
  return account.waitlist.status === 'pending';
}

function StatusPill({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-medium ring-1 ring-inset ${PILLS[tone].pill}`}
    >
      <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${PILLS[tone].dot}`} />
      {children}
    </span>
  );
}

/**
 * A column header whose meaning shows beside it on hover and on keyboard
 * focus, underlined with dots to say it has one. The meaning is also the
 * header's description for a screen reader.
 */
function Hinted({ hint, children }: { hint: string; children: ReactNode }) {
  return (
    <Tooltip content={hint}>
      <button
        type="button"
        className="ui-focus-ring cursor-help rounded uppercase tracking-wide underline decoration-dotted underline-offset-2"
      >
        {children}
      </button>
    </Tooltip>
  );
}

/** How long an application has waited for review, beside its state; the day sent on hover. */
function Waited({ account }: { account: AccountEntry }) {
  const { locale, t } = useLocale();
  const days = daysWaiting(account);
  const label =
    days === 0
      ? t('adminAccounts.waitedUnderADay')
      : t(days === 1 ? 'adminAccounts.waitedOne' : 'adminAccounts.waited', { count: days });
  const sent = dateTime(waitingSince(account), { locale, form: 'day' });
  return (
    <span
      title={t('adminAccounts.waitingSince', { date: sent })}
      className="shrink-0 rounded-md border border-border px-1.5 py-px text-[12px] tabular-nums text-muted"
    >
      {label}
    </span>
  );
}

/** An account's access, and for an application waiting, how long it has waited. */
function AccessState({ account }: { account: AccountEntry }) {
  const t = useT();
  const status = account.waitlist.status;
  return (
    <>
      <Status tone={ACCESS_TONES[status]} label={stateLabel(FILTERS, status, t)} />
      {waiting(account) && <Waited account={account} />}
    </>
  );
}

/** A state as a pill when it has a tone, as quiet text when it is the normal one. */
function Status({ tone, label }: { tone: Tone | undefined; label: string }) {
  if (tone) return <StatusPill tone={tone}>{label}</StatusPill>;
  return <span className="text-[13px] text-secondary">{label}</span>;
}

function Chevron({ open, className }: { open: boolean; className: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="currentColor"
      className={`h-3.5 w-3.5 shrink-0 transition-transform ${open ? 'rotate-90' : ''} ${className}`}
    >
      <path
        fillRule="evenodd"
        d="M7.21 14.77a.75.75 0 01.02-1.06L11.168 10 7.23 6.29a.75.75 0 111.04-1.08l4.5 4.25a.75.75 0 010 1.08l-4.5 4.25a.75.75 0 01-1.06-.02z"
        clipRule="evenodd"
      />
    </svg>
  );
}

function Unverified({ compact }: { compact: boolean }) {
  const t = useT();
  const label = t('adminAccounts.emailUnverified');
  if (!compact) return <span className="shrink-0 text-status-warning">{label}</span>;
  return (
    <span className="inline-flex shrink-0 text-status-warning" title={label}>
      <svg aria-hidden="true" viewBox="0 0 20 20" fill="currentColor" className="h-3.5 w-3.5">
        <path
          fillRule="evenodd"
          d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 6a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 6zm0 9a1 1 0 100-2 1 1 0 000 2z"
          clipRule="evenodd"
        />
      </svg>
      <span className="sr-only">{label}</span>
    </span>
  );
}

function Identity({
  account,
  open,
  density,
  controls,
  from,
  onToggle,
}: {
  account: AccountEntry;
  open: boolean;
  density: Density;
  controls: string;
  from: string;
  onToggle: () => void;
}) {
  const t = useT();
  const page = accountPage(account, from);
  const label = signInLabel(account);
  const name = accountName(account);
  const compact = density === 'compact';
  const flagged = !verified(account);
  // Without a name the row says so, and the sign-in label (the id, when it is
  // all there is) follows: on the second line, or on this one in a compact row.
  const unnamed = t('adminAccounts.unnamed');
  const labelClass = `truncate ${label === account.id ? 'font-mono' : ''}`;
  return (
    <div className="flex min-w-0 max-w-[10.5rem] items-center gap-1.5 sm:max-w-[16rem] lg:max-w-[22rem]">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? controls : undefined}
        aria-label={t('adminAccounts.detailsOf', { label: accountLabel(account, t) })}
        onClick={onToggle}
        className="ui-focus-ring -ml-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted hover:bg-surface-hover hover:text-foreground"
      >
        <Chevron open={open} className={open ? 'text-foreground' : ''} />
      </button>
      <div className="min-w-0">
        <div className="flex min-w-0 items-center gap-1.5">
          {/* The name opens the account's own page; the rest of the row opens it
              here. Its initial, its same-name mark and its card are the ones
              every admin page shows. */}
          <ListedAccountName
            account={account}
            href={page}
            name={
              name ? (
                <span className="truncate">{name}</span>
              ) : (
                <span className="truncate">
                  <span className="font-medium">{unnamed}</span>
                  {compact && (
                    <>
                      {' · '}
                      <span className={labelClass}>{label}</span>
                    </>
                  )}
                </span>
              )
            }
            // Unnamed users' links would all read the same, so theirs also say
            // how the account signs in.
            nameLabel={name ? undefined : t('adminAccounts.unnamedWithId', { id: label })}
            nameClassName={`text-[13px] hover:underline ${name ? 'font-medium text-foreground' : 'text-muted'}`}
            badge={
              account.is_admin && (
                <span className="shrink-0 rounded bg-foreground px-1.5 py-px text-[12px] font-semibold uppercase tracking-wide text-surface">
                  {t('adminAccounts.adminBadge')}
                </span>
              )
            }
          >
            {flagged && compact && <Unverified compact />}
          </ListedAccountName>
        </div>
        {!compact && (
          <div className="flex min-w-0 items-center gap-2 text-[12px] text-secondary">
            <span className={labelClass} title={label}>
              {label}
            </span>
            {flagged && <Unverified compact={false} />}
          </div>
        )}
      </div>
    </div>
  );
}

function Access({
  account,
  open,
  controls,
  onToggle,
}: {
  account: AccountEntry;
  open: boolean;
  controls: string;
  onToggle: () => void;
}) {
  const t = useT();
  return (
    <div className="inline-flex items-center gap-1.5">
      <AccessState account={account} />
      {waiting(account) && (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={open ? controls : undefined}
          aria-label={t('adminAccounts.reviewOf', { label: accountLabel(account, t) })}
          onClick={onToggle}
          className="ui-focus-ring rounded-md border border-border-strong bg-surface px-2 py-0.5 text-[12px] font-semibold text-foreground transition-colors hover:bg-surface-hover"
        >
          {t('adminAccounts.review')}
        </button>
      )}
    </div>
  );
}

function TeamsCell({
  teams,
  shown,
  wrap = false,
}: {
  teams: AccountTeam[];
  shown: number;
  /** Onto more lines when they do not fit, where there is no row to keep to one. */
  wrap?: boolean;
}) {
  const t = useT();
  if (teams.length === 0)
    return <span className="text-[13px] text-muted">{t('adminAccounts.noTeams')}</span>;
  return (
    <ul className={`flex items-center gap-1 ${wrap ? 'flex-wrap' : ''}`}>
      {teams.slice(0, shown).map((team) => {
        const role = TEAM_ROLES[team.role];
        return (
          <li key={team.id} className="min-w-0 max-w-[9rem]">
            <Link
              href={`/admin/users/teams/${encodeURIComponent(team.id)}`}
              aria-label={role ? `${team.name} (${t(role)})` : team.name}
              title={team.name}
              className="ui-focus-ring inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-surface px-1.5 py-px text-[12px] text-foreground hover:bg-surface-hover"
            >
              <span className="truncate">{team.name}</span>
              {role && <span className="shrink-0 text-secondary">{t(role)}</span>}
            </Link>
          </li>
        );
      })}
      {teams.length > shown && (
        <li className="shrink-0 text-[12px] text-muted">
          {t('adminAccounts.moreTeams', { count: teams.length - shown })}
        </li>
      )}
    </ul>
  );
}

function UserRow({
  account,
  open,
  density,
  controls,
  from,
  onToggle,
}: {
  account: AccountEntry;
  open: boolean;
  density: Density;
  controls: string;
  from: string;
  onToggle: () => void;
}) {
  const { locale, t } = useLocale();
  const compact = density === 'compact';
  // A click on the row opens it, as the chevron does; a link, a button or a
  // text selection keeps its own meaning.
  const click = (event: MouseEvent<HTMLTableRowElement>) => {
    if (event.target instanceof Element && event.target.closest(OWN_CLICKS)) return;
    if (window.getSelection()?.toString()) return;
    onToggle();
  };
  // The identity cell stays in view when the table scrolls, so it needs an
  // opaque background that follows the row's.
  const sticky = open ? 'bg-surface-muted' : 'bg-surface group-hover:bg-surface-hover';
  return (
    <tr
      onClick={click}
      className={`group cursor-pointer border-b border-border transition-colors ${
        compact ? 'h-10' : 'h-14'
      } ${open ? 'bg-surface-muted' : 'hover:bg-surface-hover'}`}
    >
      {/* Above the sticky cells of the rows under it while its account's card is open. */}
      <td
        className={`sticky left-0 z-10 py-1.5 pl-3 pr-2.5 shadow-[inset_-1px_0_0_rgb(var(--ui-border))] has-[[data-account-card]]:z-20 ${sticky}`}
      >
        <Identity
          account={account}
          open={open}
          density={density}
          controls={controls}
          from={from}
          onToggle={onToggle}
        />
      </td>
      <td className={CELL}>
        <Access account={account} open={open} controls={controls} onToggle={onToggle} />
      </td>
      <td className={CELL}>
        <Status tone={STATE_TONES[account.status]} label={stateLabel(STATES, account.status, t)} />
      </td>
      <td className={CELL}>
        <TeamsCell teams={account.teams ?? []} shown={compact ? 2 : 3} />
      </td>
      <td className={DATE}>{date(account.last_login_at, t, locale)}</td>
      <td className={DATE}>{lastActive(account, t, locale)}</td>
      <td className={`${DATE} pr-4`}>{date(account.created_at, t, locale)}</td>
    </tr>
  );
}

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
  return (account.teams ?? [])
    .map((team) => {
      const role = TEAM_ROLES[team.role];
      return role ? `${team.name} (${t(role)})` : team.name;
    })
    .join(', ');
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
        t(verified(account) ? 'adminAccounts.identityVerified' : 'adminAccounts.emailUnverified'),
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
    <dl className="grid gap-x-6 gap-y-3 text-[13px] sm:grid-cols-2 lg:grid-cols-3">
      {facts.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-[12px] font-medium uppercase tracking-wide text-secondary">
            {t(label)}
          </dt>
          <dd className="mt-0.5 break-words text-foreground">{value}</dd>
        </div>
      ))}
      {notes.map(([label, value]) => (
        <div key={label} className="min-w-0 sm:col-span-2 lg:col-span-3">
          <dt className="text-[12px] font-medium uppercase tracking-wide text-secondary">
            {t(label)}
          </dt>
          <dd className="mt-0.5 whitespace-pre-wrap break-words text-foreground">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const SUMMARY_LABEL = 'text-[12px] font-medium uppercase tracking-wide text-secondary';

/** What an account's row says, for its own page: its access, its state, its teams and its days. */
export function AccountSummary({ account }: { account: AccountEntry }) {
  const { locale, t } = useLocale();
  const items: { label: TranslationKey; value: ReactNode }[] = [
    {
      label: 'adminAccounts.column.access',
      value: (
        <span className="inline-flex items-center gap-1.5">
          <AccessState account={account} />
        </span>
      ),
    },
    {
      label: 'adminAccounts.column.account',
      value: (
        <Status tone={STATE_TONES[account.status]} label={stateLabel(STATES, account.status, t)} />
      ),
    },
    {
      label: 'adminAccounts.column.teams',
      value: <TeamsCell teams={account.teams ?? []} shown={account.teams?.length ?? 0} wrap />,
    },
    { label: 'adminAccounts.column.lastSignIn', value: date(account.last_login_at, t, locale) },
    { label: 'adminAccounts.column.lastActive', value: lastActive(account, t, locale) },
    { label: 'adminAccounts.column.joined', value: date(account.created_at, t, locale) },
  ];
  // What Last active counts is said in words here, where there is room, so
  // touch and keyboard reach it as well as the pointer.
  return (
    <>
      <dl className="flex flex-wrap gap-x-8 gap-y-3 text-[13px]">
        {items.map(({ label, value }) => (
          <div key={label} className="min-w-0">
            <dt className={SUMMARY_LABEL}>{t(label)}</dt>
            <dd className="mt-1 tabular-nums text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-[12px] text-secondary">
        {t('adminAccounts.lastActiveNote', { hint: t('adminAccounts.lastActiveHint') })}
      </p>
    </>
  );
}

export function UserTable({
  accounts,
  openId,
  density,
  from = '',
  onToggle,
  detail,
}: {
  accounts: AccountEntry[];
  /** The account whose row is open, if any. */
  openId: string | null;
  density: Density;
  /** The query of the view on screen, which an account's page goes back to. */
  from?: string;
  onToggle: (account: AccountEntry) => void;
  /** What an open row shows under it. */
  detail: (account: AccountEntry) => ReactNode;
}) {
  const t = useT();
  const head =
    'whitespace-nowrap px-2.5 py-2 text-left text-[12px] font-medium uppercase tracking-wide';
  return (
    // `container-type` lets an open row's detail size itself to the visible
    // width (100cqw) rather than the scrolled table's, so on a phone it can be
    // read and used without panning across every column.
    <SideScroll className="overflow-x-auto [container-type:inline-size]">
      <table className="min-w-full text-sm [&>tbody>tr:last-child]:border-b-0">
        <thead className="border-b border-border bg-surface-muted text-secondary">
          <tr>
            <th
              scope="col"
              className={`${head} sticky left-0 z-10 bg-surface-muted pl-10 shadow-[inset_-1px_0_0_rgb(var(--ui-border))]`}
            >
              {t('adminAccounts.column.user')}
            </th>
            {COLUMNS.map((column) => (
              <th key={column.label} scope="col" className={`${head} last:pr-4`}>
                {column.hint ? (
                  <Hinted hint={t(column.hint)}>{t(column.label)}</Hinted>
                ) : (
                  t(column.label)
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {accounts.map((account) => {
            const open = account.id === openId;
            const controls = `account-detail-${account.id}`;
            return (
              <Fragment key={account.id}>
                <UserRow
                  account={account}
                  open={open}
                  density={density}
                  controls={controls}
                  from={from}
                  onToggle={() => onToggle(account)}
                />
                {open && (
                  <tr id={controls} className="border-b border-border">
                    <td colSpan={COLUMNS.length + 1} className="bg-surface-muted p-0">
                      <div className="sticky left-0 w-[100cqw] p-3 sm:p-4">{detail(account)}</div>
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </SideScroll>
  );
}
