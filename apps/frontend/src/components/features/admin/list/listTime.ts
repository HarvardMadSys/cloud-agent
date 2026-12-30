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

/** The local calendar day, `back` days before that of `at`. */
const dayOf = (at: Date, back = 0) =>
  new Date(at.getFullYear(), at.getMonth(), at.getDate() - back).getTime();

/** `27 Dec`, and with its year when that is another one; in Chinese `12月27日`. */
export function listDay(at: Date, now = Date.now(), locale: Locale = 'en'): string {
  const another = at.getFullYear() !== new Date(now).getFullYear();
  if (locale !== 'en')
    return cachedDateTimeFormat(locale, another ? 'list-day-year' : 'list-day', {
      year: another ? 'numeric' : undefined,
      month: 'long',
      day: 'numeric',
    }).format(at);
  return `${at.getDate()} ${MONTHS[at.getMonth()]}${another ? ` ${at.getFullYear()}` : ''}`;
}

/** `30 Sep 2026`, also in that year: for a text that is kept, or that decides something. */
export const fullDay = (at: Date) => listDay(at, 0);

/** A moment as its day where it is the start of that day for the reader, else with its clock. */
export function fullMoment(value: string): string {
  const at = new Date(value);
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}`;
  return dayOf(at) === at.getTime() ? fullDay(at) : `${fullDay(at)}, ${clock}`;
}

/** A time in its two parts, the day null for today; null for a time that is missing. */
function parts(value: string | number | null | undefined, now: number, locale: Locale) {
  const at = new Date(value ?? NaN);
  if (!Number.isFinite(at.getTime())) return null;
  const today = new Date(now);
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}`;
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
 * `27 Dec, 18:20`, and with its year when that is another one. A page in the administrator's
 * language gives the words of its `ListWords`.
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
  value: string | number,
  now = Date.now(),
  { locale, unavailable }: ListTimeWords = ENGLISH,
): string {
  const at = parts(value, now, locale);
  if (!at) return unavailable;
  return at.day === null ? at.clock : join(at.day, at.clock, locale);
}
