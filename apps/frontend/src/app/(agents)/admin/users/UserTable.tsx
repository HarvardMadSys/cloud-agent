'use client';

// Admin → Users → People: one row per account, in a table drawn on the page
// with a hairline under each row. The identity column stays in view when the
// table scrolls sideways, and its chevron (or a click anywhere else on the
// row) opens the rest of the account, and its decisions and records, under the
// row. Its name opens the same on the account's own page, an address an
// administrator can share, which goes back to the view it was opened from. An
// application waiting says for how long and offers Review; a team opens that
// team.

import Link from 'next/link';
import { Fragment, type MouseEvent, type ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers/LocaleProvider';
import { Tooltip } from '@/components/ui/Tooltip';
import type { AccountEntry, AccountTeam } from '@/lib/api/accounts';
import { useOpenedAfterMount } from '@/lib/useOpenedAfterMount';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  EMPTY_VALUE,
  Fact,
  Facts,
  FINE_PRINT,
  NUMERIC,
  Status,
  TABLE_SCROLL,
  type StatusTone,
  HEAD_STATE,
  HEAD_STATES,
} from '../console';
import { dateTime, Time } from '../shared';
import type { Density } from './density';
import { accountLabel, accountName, signInLabel } from './naming';
import { FILTERS, STATES, stateLabel } from './options';
import { AccountName, ListedAccountName } from '../accountNames';
import { SideScroll } from '../SideScroll';
import { TableOutline } from '../outlines';

/**
 * The columns after the user's. One whose value needs explaining says what it
 * counts on hover and on keyboard focus, and to a screen reader.
 */
const COLUMNS: { label: TranslationKey; hint?: TranslationKey; day?: boolean }[] = [
  { label: 'adminAccounts.column.access' },
  { label: 'adminAccounts.column.account' },
  { label: 'adminAccounts.column.teams' },
  { label: 'adminAccounts.column.lastSignIn', day: true },
  { label: 'adminAccounts.column.lastActive', hint: 'adminAccounts.lastActiveHint', day: true },
  { label: 'adminAccounts.column.joined', day: true },
];
const TEAM_ROLES: Partial<Record<AccountTeam['role'], TranslationKey>> = {
  owner: 'adminAccounts.team.owner',
  admin: 'adminAccounts.team.admin',
};

/**
 * The access an application has led to, in words with a dot. Approved is the
 * normal state and has no dot; waiting is the one that asks for something.
 */
const ACCESS_TONES: Partial<Record<string, StatusTone>> = {
  pending: 'active',
  rejected: 'bad',
  revoked: 'bad',
  not_applied: 'off',
};
/** The account's own state; active is the normal one and has no dot. */
const STATE_TONES: Partial<Record<string, StatusTone>> = {
  suspended: 'warning',
  deleted: 'off',
};
/**
 * The interactive parts of a row, whose clicks are their own and not the
 * row's, and the account's card, which opens over the row.
 */
const OWN_CLICKS =
  'a, button, input, textarea, select, label, [role="combobox"], [data-account-card]';
const CELL = `${DATA_TD} whitespace-nowrap`;
const DATE = `${CELL} ${NUMERIC} text-muted`;
/**
 * The identity cell stays in view when the table scrolls sideways, so it is
 * opaque: the page's colour, with the row's tint over it under the pointer.
 */
const STICKY = 'sticky left-0 z-10 shadow-[inset_-1px_0_0_rgb(var(--ui-border))]';
const STICKY_TINT =
  'bg-surface group-hover:bg-[linear-gradient(rgb(var(--ui-surface-muted)/0.5),rgb(var(--ui-surface-muted)/0.5))]';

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
        className="ui-focus-ring cursor-help rounded underline decoration-dotted underline-offset-2"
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
      className="shrink-0 text-xs tabular-nums text-muted"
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
      <State tone={ACCESS_TONES[status]} label={stateLabel(FILTERS, status, t)} />
      {waiting(account) && <Waited account={account} />}
    </>
  );
}

/** A state in words: with a dot when it has a tone, plain when it is the normal one. */
function State({ tone, label }: { tone: StatusTone | undefined; label: string }) {
  if (tone) return <Status tone={tone}>{label}</Status>;
  return <span className="text-foreground">{label}</span>;
}

function Chevron({ open, className }: { open: boolean; className: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="currentColor"
      className={`h-3.5 w-3.5 shrink-0 transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-90' : ''} ${className}`}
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
        className="ui-focus-ring -my-0.5 -ml-1 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted hover:bg-surface-hover hover:text-foreground"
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
            nameClassName={`text-sm hover:underline ${name ? 'font-medium text-foreground' : 'text-muted'}`}
            badge={
              account.is_admin && (
                <span className="shrink-0 text-xs text-secondary">
                  {t('adminAccounts.adminBadge')}
                </span>
              )
            }
          >
            {flagged && compact && <Unverified compact />}
          </ListedAccountName>
        </div>
        {!compact && (
          <div className="flex min-w-0 items-center gap-2 text-xs text-secondary">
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
    <div className="inline-flex items-center gap-2">
      <AccessState account={account} />
      {waiting(account) && (
        <button
          type="button"
          aria-expanded={open}
          aria-controls={open ? controls : undefined}
          aria-label={t('adminAccounts.reviewOf', { label: accountLabel(account, t) })}
          onClick={onToggle}
          className="ui-focus-ring -my-0.5 rounded-md border border-border-strong bg-surface px-2 py-0.5 text-xs font-semibold text-foreground transition-colors hover:bg-surface-hover"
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
  if (teams.length === 0) return <span className="text-muted">{t('adminAccounts.noTeams')}</span>;
  return (
    <ul className={`flex items-center gap-x-3 gap-y-1 ${wrap ? 'flex-wrap' : ''}`}>
      {teams.slice(0, shown).map((team) => {
        const role = TEAM_ROLES[team.role];
        return (
          <li key={team.id} className="min-w-0 max-w-[9rem]">
            <Link
              href={`/admin/users/teams/${encodeURIComponent(team.id)}`}
              aria-label={role ? `${team.name} (${t(role)})` : team.name}
              title={team.name}
              className="ui-focus-ring inline-flex max-w-full items-baseline gap-1.5 rounded text-foreground hover:underline"
            >
              <span className="truncate">{team.name}</span>
              {role && <span className="shrink-0 text-xs text-secondary">{t(role)}</span>}
            </Link>
          </li>
        );
      })}
      {teams.length > shown && (
        <li className="shrink-0 text-xs text-muted">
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
  const sticky = open ? 'bg-surface-muted' : STICKY_TINT;
  return (
    <tr
      onClick={click}
      className={`group cursor-pointer ${compact ? 'h-10' : 'h-14'} ${
        open ? 'bg-surface-muted' : DATA_ROW
      }`}
    >
      {/* Above the sticky cells of the rows under it, and the console's notices, while its
          account's card is open. */}
      <td className={`${DATA_TD} ${STICKY} has-[[data-account-card]]:z-30 ${sticky}`}>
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
        <State tone={STATE_TONES[account.status]} label={stateLabel(STATES, account.status, t)} />
      </td>
      <td className={CELL}>
        <TeamsCell teams={account.teams ?? []} shown={compact ? 2 : 3} />
      </td>
      <td className={DATE}>{date(account.last_login_at, t, locale)}</td>
      <td className={DATE}>{lastActive(account, t, locale)}</td>
      <td className={DATE}>{date(account.created_at, t, locale)}</td>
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
    <dl className={HEAD_STATES}>
      <div className={HEAD_STATE}>
        <dt className="text-secondary">{t('adminAccounts.column.access')}</dt>
        <dd className="inline-flex items-center gap-2">
          <AccessState account={account} />
        </dd>
      </div>
      <div className={HEAD_STATE}>
        <dt className="text-secondary">{t('adminAccounts.column.account')}</dt>
        <dd>
          <State tone={STATE_TONES[account.status]} label={stateLabel(STATES, account.status, t)} />
        </dd>
      </div>
    </dl>
  );
}

/** A day, or "Never" set quietly when there is none. */
function Day({ value, never }: { value: string | null | undefined; never: TranslationKey }) {
  const { locale, t } = useLocale();
  if (!value) return <span className={EMPTY_VALUE}>{t(never)}</span>;
  return <Time value={value} locale={locale} form="day" />;
}

/**
 * What an account's row says beside its states, for its own page: its teams
 * and its days. What Last active counts is said in words under them, where
 * there is room, so touch and keyboard reach it as well as the pointer.
 */
export function AccountSummary({ account }: { account: AccountEntry }) {
  const t = useT();
  return (
    <div>
      <Facts columns>
        <Fact label={t('adminAccounts.column.teams')}>
          <TeamsCell teams={account.teams ?? []} shown={account.teams?.length ?? 0} wrap />
        </Fact>
        <Fact label={t('adminAccounts.column.lastSignIn')}>
          <span className="tabular-nums">
            <Day value={account.last_login_at} never="adminAccounts.never" />
          </span>
        </Fact>
        <Fact label={t('adminAccounts.column.lastActive')}>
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
      <p className={`mt-2 ${FINE_PRINT}`}>
        {t('adminAccounts.lastActiveNote', { hint: t('adminAccounts.lastActiveHint') })}
      </p>
    </div>
  );
}

/** The table's outline, while its accounts are read. */
export function UserTableOutline({ rows, density }: { rows: number; density: Density }) {
  const t = useT();
  return (
    <TableOutline
      rows={rows}
      // A row and its hairline; the last has none.
      row={density === 'compact' ? 'h-[41px] last:h-10' : 'h-[57px] last:h-14'}
      columns={[
        {
          label: <span className="pl-7">{t('adminAccounts.column.user')}</span>,
          bone: 'ml-7 w-28 sm:w-40',
          lines: density === 'compact' ? 1 : 2,
        },
        ...COLUMNS.map(({ label, day }) => ({ label: t(label), bone: 'w-16', end: day })),
      ]}
    />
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
  // False for the row a link opened with the page, which is simply there.
  const opened = useOpenedAfterMount(openId);
  return (
    // `container-type` lets an open row's detail size itself to the visible
    // width (100cqw) rather than the scrolled table's, so on a phone it can be
    // read and used without panning across every column.
    <SideScroll localized className={`${TABLE_SCROLL} [container-type:inline-size]`}>
      <table className={DATA_TABLE}>
        <thead>
          <tr>
            <th scope="col" className={`${DATA_TH} ${STICKY} bg-surface pl-10`}>
              {t('adminAccounts.column.user')}
            </th>
            {COLUMNS.map((column) => (
              <th
                key={column.label}
                scope="col"
                className={column.day ? `${DATA_TH} text-right` : DATA_TH}
              >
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
                  <tr id={controls} className="[&:last-child>*]:border-b-0">
                    <td
                      colSpan={COLUMNS.length + 1}
                      className="border-b border-border/60 bg-surface-muted p-0"
                    >
                      {/* An account the reader opens fades in. Opacity only:
                          the detail is pinned to the scrolling table's left
                          edge, and holds menus placed on the viewport. */}
                      <div
                        className={`sticky left-0 w-[100cqw] p-3 sm:p-4 ${opened ? 'ui-enter' : ''}`}
                      >
                        {detail(account)}
                      </div>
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
