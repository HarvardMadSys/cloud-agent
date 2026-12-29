// What the form for an announcement holds, and the message the server makes of it.

import type { WaitlistStatus } from '@/lib/api/accounts';
import type { MailMessage } from '@/lib/api/accountAdmin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { Refusal } from '@/lib/utils/errors';

export type Kind = 'maintenance' | 'announcement' | 'custom';

/** What each ready-made message asks for. The server writes the rest around it. */
export const TEMPLATE_FIELDS: Record<
  Exclude<Kind, 'custom'>,
  { field: string; label: TranslationKey; long?: boolean }[]
> = {
  maintenance: [
    { field: 'date', label: 'adminAccounts.mail.field.date' },
    { field: 'duration', label: 'adminAccounts.mail.field.duration' },
  ],
  announcement: [
    { field: 'feature_name', label: 'adminAccounts.mail.field.featureName' },
    { field: 'description', label: 'adminAccounts.mail.field.description', long: true },
  ],
};

/** Everything typed, so that another start and back again loses nothing. */
export interface Draft {
  kind: Kind;
  fields: Record<string, string>;
  subject: string;
  body: string;
  statuses: MailMessage['target_statuses'];
  admissions: WaitlistStatus[];
}

export const EMPTY_DRAFT: Draft = {
  kind: 'maintenance',
  fields: {},
  subject: '',
  body: '',
  statuses: ['active'],
  admissions: ['approved'],
};

/** Whether nothing is missing: the server would send a template with a gap in it. */
export function isComplete({ kind, fields, subject, body, statuses, admissions }: Draft): boolean {
  if (statuses.length === 0 || admissions.length === 0) return false;
  if (kind === 'custom') return Boolean(subject.trim() && body.trim());
  return TEMPLATE_FIELDS[kind].every(({ field }) => fields[field]?.trim());
}

/**
 * The message as it stands, with `gap` in place of what a template still misses. Only what this
 * start uses goes with it.
 */
export function messageOf(draft: Draft, gap = ''): MailMessage {
  const { kind, fields, subject, body, statuses, admissions } = draft;
  const own = kind === 'custom';
  const filled = own
    ? []
    : TEMPLATE_FIELDS[kind].map(({ field }) => [field, fields[field]?.trim() || gap]);
  return {
    template_key: own ? null : kind,
    template_vars: Object.fromEntries(filled),
    subject: own ? subject : '',
    body_markdown: own ? body : '',
    target_statuses: statuses,
    target_admissions: admissions,
  };
}

/** The message to preview, or null while the server has nothing to show for it. */
export function previewable(draft: Draft): MailMessage | null {
  const { kind, statuses, admissions } = draft;
  if (kind === 'custom' ? !isComplete(draft) : !statuses.length || !admissions.length) return null;
  return messageOf(draft, '…');
}

/** The start of the current minute, as a `datetime-local` value: the earliest time to send at. */
export function earliestMinute(): string {
  const now = new Date();
  const pad = (part: number) => String(part).padStart(2, '0');
  const day = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  return `${day}T${pad(now.getHours())}:${pad(now.getMinutes())}`;
}

/**
 * The latest time to send at, in this browser's time zone. The server reads a year of four digits,
 * and a time past the year 9999 in UTC goes out in `toISOString`'s six-digit form (`+010000-…Z`). A
 * day before the end of that year, this one is still within it in UTC from any time zone.
 */
export const LATEST_MINUTE = '9999-12-30T00:00';

/** How long ago the time may be when the message is created: the server's grace. */
const SCHEDULE_GRACE_MS = 60_000;

// A time's own refusals, which choosing another one answers.
export const WHEN_PAST = new Refusal('adminAccounts.mail.whenPast');
export const WHEN_LATE = new Refusal('adminAccounts.mail.whenLate');

/**
 * Why the message cannot go at `at`: a time already past would go at the next pass and not when the
 * question said, and one past `LATEST_MINUTE` the server may not be able to read.
 */
export function refusalOf(at: Date | null): Refusal | null {
  if (at === null) return null;
  // A year past 9999, which a picker may take, may not parse at all (NaN): refused too.
  if (!(at.getTime() <= new Date(LATEST_MINUTE).getTime())) return WHEN_LATE;
  return at.getTime() < Date.now() - SCHEDULE_GRACE_MS ? WHEN_PAST : null;
}
