// How the admin pages say a day and a time: `28 Dec 2026, 23:46` for a moment, `Yesterday, 22:10`
// for one in a list, `28 Dec` for a day. All are the reader's own, except where a function says
// UTC. None is in the browser's language: English, or `locale` on a page that follows the
// administrator's.

import type { Locale } from '@/lib/i18n/locales';
import { cachedDateTimeFormat, cachedRelativeTimeFormat } from '@/lib/intlCache';

/** The language of a list's times, and its word for one that is missing. */
export interface ListTimeWords {
  locale: Locale;
  unavailable: string;
}

const ENGLISH: ListTimeWords = { locale: 'en', unavailable: 'Unavailable' };

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const two = (value: number) => String(value).padStart(2, '0');

/** What can be said as a time. */
export function readable(value: string | null | undefined): value is string {
  return Boolean(value) && Number.isFinite(Date.parse(value ?? ''));
}

const isTime = (at: Date) => Number.isFinite(at.getTime());

/** `23:46`, or `23:46:12`. */
function clockOf(at: Date, { utc = false, seconds = false } = {}): string {
  if (!isTime(at)) return ENGLISH.unavailable;
  const clock = utc
    ? [at.getUTCHours(), at.getUTCMinutes(), at.getUTCSeconds()]
    : [at.getHours(), at.getMinutes(), at.getSeconds()];
  return clock
    .slice(0, seconds ? 3 : 2)
    .map(two)
    .join(':');
}

/** `EST`; in Chinese `GMT-5`. */
const zoneOf = (at: Date, locale: Locale) =>
  cachedDateTimeFormat(locale, 'zone', { timeZoneName: 'short' })
    .formatToParts(at)
    .find(({ type }) => type === 'timeZoneName')?.value ?? '';

/** The local calendar day, `back` days before that of `at`. */
const dayOf = (at: Date, back = 0) =>
  new Date(at.getFullYear(), at.getMonth(), at.getDate() - back).getTime();

/**
 * Whether a list says the year of a day: one six months away or more, before or after today. So no
 * two days read alike, and `28 Dec` is the one that is near.
 */
export function saysYear(at: Date, now = Date.now()): boolean {
  const today = new Date(now);
  const away = (months: number) => {
    const [year, month] = [today.getFullYear(), today.getMonth() + months];
    // Six months from the 31st is the last day of a month that has no 31st.
    const last = new Date(year, month + 1, 0).getDate();
    return new Date(year, month, Math.min(today.getDate(), last)).getTime();
  };
  const day = dayOf(at);
  return day <= away(-6) || day >= away(6);
}

function dayName(at: Date, year: boolean, locale: Locale = 'en'): string {
  if (!isTime(at)) return ENGLISH.unavailable;
  if (locale !== 'en')
    return cachedDateTimeFormat(locale, year ? 'list-day-year' : 'list-day', {
      year: year ? 'numeric' : undefined,
      month: 'long',
      day: 'numeric',
    }).format(at);
  return `${at.getDate()} ${MONTHS[at.getMonth()]}${year ? ` ${at.getFullYear()}` : ''}`;
}

/** `27 Dec`, or `27 Dec 2025` where `saysYear`; in Chinese `12月27日`. */
export const listDay = (at: Date, now?: number, locale?: Locale) =>
  dayName(at, saysYear(at, now), locale);

/** `30 Sep 2026`, also in that year: for a text that is kept, or that decides something. */
export const fullDay = (at: Date, locale?: Locale) => dayName(at, true, locale);

/** A moment as its day where it is the start of that day for the reader, else with its clock. */
export function fullMoment(value: string, locale?: Locale): string {
  const at = new Date(value);
  return dayOf(at) === at.getTime() ? fullDay(at, locale) : dateTime(value, { locale });
}

/** A time in its two parts, the day null for today; null for a time that is missing. */
function parts(value: string | number | null | undefined, now: number, locale: Locale) {
  const at = new Date(value ?? NaN);
  if (!isTime(at)) return null;
  const today = new Date(now);
  const clock = clockOf(at);
  if (dayOf(at) === dayOf(today)) return { day: null, clock };
  const yesterday = dayOf(at) === dayOf(today, 1);
  return { day: yesterday ? dayWord(-1, locale) : listDay(at, now, locale), clock };
}

/** Today or yesterday, as a word. */
function dayWord(from: 0 | -1, locale: Locale): string {
  if (locale === 'en') return from ? 'Yesterday' : 'Today';
  return cachedRelativeTimeFormat(locale, 'list-day', { numeric: 'auto' }).format(from, 'day');
}

const join = (day: string, clock: string, locale: Locale) =>
  locale === 'en' ? `${day}, ${clock}` : `${day} ${clock}`;

/**
 * When a row's event was, in the reader's own time: `Today, 09:12`, `Yesterday, 18:20`,
 * `27 Dec, 18:20`, or `27 Dec 2025, 18:20` where `saysYear`. A page in the administrator's language
 * gives the words of its `ListWords`.
 */
export function listTime(
  value: string | number | null | undefined,
  now = Date.now(),
  { locale, unavailable }: ListTimeWords = ENGLISH,
): string {
  const at = parts(value, now, locale);
  if (!at) return unavailable;
  return join(at.day ?? dayWord(0, locale), at.clock, locale);
}

/** The same inside a sentence, where today is only its clock. */
export function clockTime(
  value: string | number | null | undefined,
  now = Date.now(),
  { locale, unavailable }: ListTimeWords = ENGLISH,
): string {
  const at = parts(value, now, locale);
  if (!at) return unavailable;
  return at.day === null ? at.clock : join(at.day, at.clock, locale);
}

/**
 * A moment in full: `28 Dec 2026, 23:46`, or `28 Dec 2026, 23:46:12 EST` with `seconds` and `zone`.
 * Measurements asks for a `form`: `short` is `clockTime`, and `time` only the clock.
 */
export function dateTime(
  value: string | null | undefined,
  {
    locale = 'en',
    seconds,
    zone,
    form,
  }: { locale?: Locale; seconds?: boolean; zone?: boolean; form?: 'short' | 'time' } = {},
): string {
  if (!readable(value)) return ENGLISH.unavailable;
  if (form === 'short') return clockTime(value);
  const at = new Date(value);
  if (form === 'time') return clockOf(at);
  const moment = join(fullDay(at, locale), clockOf(at, { seconds }), locale);
  return zone ? `${moment} ${zoneOf(at, locale)}` : moment;
}

/** `29 Dec 2026, 04:46 UTC`, or with its seconds. */
export function utcTime(
  value: string | null | undefined,
  { locale = 'en', seconds }: { locale?: Locale; seconds?: boolean } = {},
): string {
  if (!readable(value)) return ENGLISH.unavailable;
  const clock = clockOf(new Date(value), { utc: true, seconds });
  return `${join(utcDayName(value, { locale, year: 'always' }), clock, locale)} UTC`;
}

/**
 * What hovering a time shows: to the second with its zone, and the same instant in UTC below.
 * Nothing where there is no time.
 */
export function timeTitle(value: string, locale?: Locale): string;
export function timeTitle(value: string | null | undefined, locale?: Locale): string | undefined;
export function timeTitle(value: string | null | undefined, locale?: Locale) {
  if (value === null || value === undefined) return undefined;
  if (!readable(value)) return ENGLISH.unavailable;
  const local = dateTime(value, { locale, seconds: true, zone: true });
  return `${local}\n${utcTime(value, { locale, seconds: true })}`;
}

/** The same for a window, each line from its start to its end. */
export function windowTitle({
  since,
  until,
}: {
  since?: string | null;
  until?: string | null;
}): string {
  const ends = [since, until];
  const local = ends.map((end) => dateTime(end, { seconds: true, zone: true }));
  const utc = ends.map((end) => utcTime(end, { seconds: true }));
  return `${local.join(' to ')}\n${utc.join(' to ')}`;
}

/** `04:46`, in UTC. */
export const utcClock = (value: string | number) => clockOf(new Date(value), { utc: true });

/**
 * The UTC day of an instant, such as the days that Usage counts: `29 Dec`, or `29 Dec 2025` where
 * `saysYear`. The names under a chart leave the year out.
 */
export function utcDayName(
  value: string | number | null | undefined,
  { locale, year }: { locale?: Locale; year?: 'always' | 'never' } = {},
): string {
  const at = new Date(value ?? NaN);
  const day = new Date(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate());
  return dayName(day, year ? year === 'always' : saysYear(day), locale);
}
