'use client';

// How a message, its people and its times are said, in the administrator's language.

import type { ReactNode } from 'react';
import { listTime } from '@/components/features/admin/list/listTime';
import { useLocale } from '@/components/providers/LocaleProvider';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { WaitlistStatus } from '@/lib/api/accounts';
import type { MailEntry, MailMessage, MailRecipient } from '@/lib/api/accountAdmin';
import { LOCALE_HTML_LANG, type Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { Time } from '../../shared';
import { useListTimeWords } from '../listWords';

type State<T> = Record<T extends string ? T : never, { label: TranslationKey; tone: StatusTone }>;

const MAIL_STATES: State<MailEntry['status']> = {
  scheduled: { label: 'adminAccounts.mail.status.scheduled', tone: 'info' },
  sending: { label: 'adminAccounts.mail.status.sending', tone: 'info' },
  sent: { label: 'adminAccounts.mail.status.sent', tone: 'success' },
  failed: { label: 'adminAccounts.mail.status.failed', tone: 'error' },
  cancelled: { label: 'adminAccounts.mail.status.cancelled', tone: 'neutral' },
};

const RECIPIENT_STATES: State<MailRecipient['status']> = {
  pending: { label: 'adminAccounts.mail.recipient.pending', tone: 'neutral' },
  sent: { label: 'adminAccounts.mail.recipient.sent', tone: 'success' },
  failed: { label: 'adminAccounts.mail.recipient.failed', tone: 'error' },
  skipped: { label: 'adminAccounts.mail.recipient.skipped', tone: 'neutral' },
};

function StateWord({ state, className }: { state: MailEntry['status']; className?: string }) {
  const { t } = useLocale();
  const { label, tone } = MAIL_STATES[state];
  return (
    <StatusText tone={tone} className={className}>
      {t(label)}
    </StatusText>
  );
}

/** One without a time of its own is stored as scheduled until the next pass takes it. */
export function MailState({ entry, className }: { entry: MailEntry; className?: string }) {
  const { t } = useLocale();
  if (entry.status === 'scheduled' && entry.scheduled_at === null)
    return (
      <StatusText tone="info" className={className}>
        {t('adminAccounts.mail.status.waiting')}
      </StatusText>
    );
  return <StateWord state={entry.status} className={className} />;
}

/** The people of a cancelled message stay stored as pending, and nothing will reach them. */
export function RecipientState({ row, cancelled }: { row: MailRecipient; cancelled: boolean }) {
  const { t } = useLocale();
  const state = RECIPIENT_STATES[cancelled && row.status === 'pending' ? 'skipped' : row.status];
  return <StatusText tone={state.tone}>{t(state.label)}</StatusText>;
}

/** The access an announcement can go to, by the names the list of people has for it. */
export const ADMISSIONS: { value: WaitlistStatus; label: TranslationKey }[] = [
  { value: 'approved', label: 'adminAccounts.count.approved' },
  { value: 'pending', label: 'adminAccounts.count.waiting' },
  { value: 'not_applied', label: 'adminAccounts.filter.notApplied' },
  { value: 'rejected', label: 'adminAccounts.filter.rejected' },
  { value: 'revoked', label: 'adminAccounts.count.withdrawn' },
];

/** A closed account (stored as `deleted`) is never mailed, so it is no audience. */
export const STATUSES: {
  value: MailMessage['target_statuses'][number];
  label: TranslationKey;
}[] = [
  { value: 'active', label: 'adminAccounts.state.active' },
  { value: 'suspended', label: 'adminAccounts.state.suspended' },
];

/** `Approved users`, `Approved and waiting users (active and suspended)`, `Everyone`. */
export function audience(
  { target_admissions, target_statuses }: MailEntry,
  t: Translator,
  locale: Locale,
): string {
  const list = new Intl.ListFormat(LOCALE_HTML_LANG[locale], { type: 'conjunction' });
  const named = (options: { value: string; label: TranslationKey }[], chosen: string[]) =>
    options.filter(({ value }) => chosen.includes(value)).map(({ label }) => t(label));
  const inSentence = ([first, ...rest]: string[]) =>
    list.format([first ?? '', ...rest.map((word) => word.toLocaleLowerCase(locale))]);
  const access = inSentence(named(ADMISSIONS, target_admissions));
  const who =
    target_admissions.length === ADMISSIONS.length
      ? t('adminAccounts.mail.everyone')
      : t('adminAccounts.mail.audience', { access });
  // Active accounts alone is what an announcement goes to unless somebody chose otherwise.
  if (target_statuses.length === 1 && target_statuses[0] === 'active') return who;
  const accounts = list.format(
    named(STATUSES, target_statuses).map((word) => word.toLocaleLowerCase(locale)),
  );
  return t('adminAccounts.mail.audienceAccounts', { who, accounts });
}

/** A time in a list, short; its zone and UTC are on hover. */
export function ListedTime({ value }: { value: string }): ReactNode {
  const words = useListTimeWords();
  return (
    <Time value={value} locale={words.locale}>
      {listTime(value, undefined, words)}
    </Time>
  );
}

/** When it went out, goes out or, until then, was written. */
export const timeOf = ({ sent_at, scheduled_at, created_at }: MailEntry) =>
  sent_at ?? scheduled_at ?? created_at;
