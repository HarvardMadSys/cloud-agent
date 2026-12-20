import type { Translator } from '@/lib/i18n/translate';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** The dictionary's words for "now", minutes, hours and days, in each form. */
const FORMS = {
  short: {
    now: 'sidebar.justNow',
    minutes: 'sidebar.minutesAgo',
    hours: 'sidebar.hoursAgo',
    days: 'sidebar.daysAgo',
  },
  ago: {
    now: 'sidebar.agoJustNow',
    minutes: 'sidebar.agoMinutes',
    hours: 'sidebar.agoHours',
    days: 'sidebar.agoDays',
  },
} as const;

/**
 * When a conversation last moved, as the short label a list row can afford:
 * `3m`, `2h`, `5d`, then a calendar date once "days ago" stops meaning much.
 *
 * Every piece comes from the dictionary — the date included — so the label
 * follows the reader's language without a second locale source, and renders
 * the same in every browser. Null when the time is unknown, so the row shows
 * nothing rather than "now".
 *
 * The `ago` form is the phrase a label can hold, such as the state icon's
 * "Stopped · 14h ago": `just now`, `3m ago`, `2h ago`, `5d ago`, then the
 * same calendar date.
 */
export function activityLabel(
  iso: string | null | undefined,
  now: number,
  t: Translator,
  form: keyof typeof FORMS = 'short',
): string | null {
  const time = Date.parse(iso ?? '');
  if (!Number.isFinite(time)) return null;
  const elapsed = Math.max(0, now - time);
  const keys = FORMS[form];
  if (elapsed < MINUTE) return t(keys.now);
  if (elapsed < HOUR) return t(keys.minutes, { count: Math.floor(elapsed / MINUTE) });
  if (elapsed < DAY) return t(keys.hours, { count: Math.floor(elapsed / HOUR) });
  if (elapsed < 7 * DAY) return t(keys.days, { count: Math.floor(elapsed / DAY) });
  const date = new Date(time);
  const vars = { year: date.getFullYear(), month: date.getMonth() + 1, day: date.getDate() };
  return date.getFullYear() === new Date(now).getFullYear()
    ? t('sidebar.dateThisYear', vars)
    : t('sidebar.dateOtherYear', vars);
}
