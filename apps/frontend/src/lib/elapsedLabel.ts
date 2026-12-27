import type { Translator } from '@/lib/i18n/translate';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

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

/* Relative time shared by sidebar activity and subscription snapshots. */
export function elapsedLabel(elapsed: number, t: Translator, form: keyof typeof FORMS): string {
  const keys = FORMS[form];
  if (elapsed < MINUTE) return t(keys.now);
  if (elapsed < HOUR) return t(keys.minutes, { count: Math.floor(elapsed / MINUTE) });
  if (elapsed < DAY) return t(keys.hours, { count: Math.floor(elapsed / HOUR) });
  return t(keys.days, { count: Math.floor(elapsed / DAY) });
}
