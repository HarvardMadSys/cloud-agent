import type { ReactNode } from 'react';
import { APIError } from '@/lib/utils/errors';
import { ScreenMessage } from '@/components/ui/ScreenMessage';

export function accessDenied(error: unknown): boolean {
  return error instanceof APIError && (error.statusCode === 401 || error.statusCode === 403);
}

/** The server has no such thing, or no longer has it. */
export function notFound(error: unknown): boolean {
  return error instanceof APIError && error.statusCode === 404;
}

export const BUTTON = 'ui-button ui-button-secondary';
export const DANGER_BUTTON = 'ui-button ui-button-danger';
export const TOOLBAR_SELECT = 'ui-input px-3 transition-colors hover:border-accent';
export const INPUT = 'ui-input w-full placeholder:text-muted';

/** How the console, which is in English for every administrator, asks with `useConfirm`. */
export const ADMIN_CONFIRM = { cancelLabel: 'Cancel', lang: 'en' } as const;

export function AdminRequired({
  message = 'This page is visible to admins only.',
}: {
  message?: string;
}) {
  return (
    <ScreenMessage lang="en" title="Admin access required">
      {message}
    </ScreenMessage>
  );
}

const DATE_FORMS = {
  // The long time style names the zone.
  exact: { dateStyle: 'medium', timeStyle: 'long' },
  short: {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  },
  day: { year: 'numeric', month: 'numeric', day: 'numeric' },
  monthDay: { month: 'short', day: 'numeric' },
  time: { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
} satisfies Record<string, Intl.DateTimeFormatOptions>;

export type DateForm = keyof typeof DATE_FORMS;

/**
 * Making a formatter takes some forty times as long as using one, and a list formats several
 * instants per row. They are kept only until the running task ends: each keeps the time zone it was
 * made in, and the viewer's can change.
 */
const formatters = new Map<string, Intl.DateTimeFormat>();

function formatter(locale: string, form: DateForm, utc: boolean): Intl.DateTimeFormat {
  const key = `${locale} ${form} ${utc}`;
  const kept = formatters.get(key);
  if (kept) return kept;
  const options: Intl.DateTimeFormatOptions = DATE_FORMS[form];
  const made = new Intl.DateTimeFormat(locale, utc ? { ...options, timeZone: 'UTC' } : options);
  if (formatters.size === 0) queueMicrotask(() => formatters.clear());
  formatters.set(key, made);
  return made;
}

function readable(value: string | null | undefined): value is string {
  return Boolean(value) && Number.isFinite(Date.parse(value ?? ''));
}

/**
 * An instant in the viewer's local time with its zone named, or in UTC. Never in the browser's
 * default language: English, or `locale` on a page that follows the administrator's.
 */
export function dateTime(
  value: string | null | undefined,
  {
    locale = 'en-US',
    form = 'exact',
    utc = false,
  }: { locale?: string; form?: DateForm; utc?: boolean } = {},
): string {
  if (!readable(value)) return 'Unavailable';
  return formatter(locale, form, utc).format(new Date(value));
}

/** The exact local time, and the same instant in UTC below it. */
export function timeTitle(value: string | null | undefined, locale?: string): string | undefined {
  if (!readable(value)) return undefined;
  return `${dateTime(value, { locale })}\n${dateTime(value, { locale, utc: true })}`;
}

/**
 * `children` (a relative time or a shorter form), or else the exact local time; hovering shows both
 * exact readings.
 */
export function Time({
  value,
  locale,
  form,
  fallback = 'Unavailable',
  className,
  children,
}: {
  value: string | null | undefined;
  locale?: string;
  form?: DateForm;
  fallback?: string;
  className?: string;
  children?: ReactNode;
}) {
  if (!readable(value)) return <span className={className}>{fallback}</span>;
  return (
    <time dateTime={value} title={timeTitle(value, locale)} className={className}>
      {children ?? dateTime(value, { locale, form })}
    </time>
  );
}

/**
 * For a details view: touch, keyboard and screen-reader users cannot reach the UTC reading on
 * hover. It is left out where the local time is UTC.
 */
export function TimeWithUtc({ value }: { value: string | null | undefined }) {
  if (!readable(value)) return <Time value={value} />;
  const utc = dateTime(value, { utc: true });
  return (
    <>
      <Time value={value} />
      {utc === dateTime(value) ? null : <span className="block text-xs text-muted">{utc}</span>}
    </>
  );
}

/** `12s ago`, `4m ago`, `5h ago`, `3d ago`: an age in seconds, for what reports in often. */
export function formatAge(seconds: number): string {
  // Rounded before the unit is chosen, so 59.6 seconds is a minute, not "60s".
  const whole = Math.max(0, Math.round(seconds));
  if (whole < 60) return `${whole}s ago`;
  const minutes = Math.floor(whole / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

/** `42m`, `3h`, `12d`: how long something has lasted, in one unit. */
export const shortAge = (seconds: number) => formatAge(seconds).replace(' ago', '');

/** When something happened: `just now`, its age, and after a week the local calendar day. */
export function ago(value: string | null | undefined, now: number = Date.now()): string {
  const time = Date.parse(value ?? '');
  if (!Number.isFinite(time)) return 'Unavailable';
  const seconds = Math.floor((now - time) / 1000);
  if (seconds < 60) return 'just now';
  if (seconds < 7 * 86_400) return formatAge(seconds);
  return formatter('en-US', 'monthDay', false).format(time);
}

const ENGLISH_NUMBER = new Intl.NumberFormat('en-US');

/** `1,234`, never in the browser's own locale, which would read `1.234` beside English words. */
export function number(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? ENGLISH_NUMBER.format(value)
    : 'Unavailable';
}

/** A count with its noun in the right number: "1 sandbox", "2 sandboxes". */
export function countOf(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}
