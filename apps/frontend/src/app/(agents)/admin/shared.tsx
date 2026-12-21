import type { ReactNode } from 'react';
import { APIError } from '@/lib/utils/errors';

/** Whether a failed admin request says this account has no admin access (401 or 403). */
export function accessDenied(error: unknown): boolean {
  return error instanceof APIError && (error.statusCode === 401 || error.statusCode === 403);
}

export const CARD = 'ui-card rounded-2xl';
// Shared semantic controls retain a solid, offset theme-aware focus indicator.
export const BUTTON = 'ui-button ui-button-secondary min-h-11';
//: A button whose action deletes something: the design system's red.
export const DANGER_BUTTON = 'ui-button ui-button-danger min-h-11';
//: A compact select for a toolbar, sized to sit beside a segmented control.
export const TOOLBAR_SELECT = 'ui-input min-h-11 px-3 transition-colors hover:border-accent';
//: An icon-only toolbar button; its label lives in aria-label and the tooltip.
export const ICON_BUTTON = 'ui-icon-button ui-button-ghost h-11 w-11 shrink-0';
export const INPUT = 'ui-input min-h-11 w-full placeholder:text-muted';

/**
 * What an account without admin access sees instead of an admin page: the
 * admin layout shows it for every Admin page, and a page shows it when its
 * reads are refused, so by default it names no page in particular. A page
 * that says what it withholds passes its own `message`.
 */
export function AdminRequired({
  message = 'This page is visible to admins only.',
}: {
  message?: string;
}) {
  return (
    <div lang="en" className="flex flex-1 flex-col items-center justify-center gap-3 p-8">
      <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
        Admin access required
      </h1>
      <p className="text-sm text-gray-500 dark:text-gray-400">{message}</p>
    </div>
  );
}

/**
 * An error, with a Retry button that reads again. Without `onRetry` it shows
 * no button, as a settings form does once it holds what it read.
 */
export function RetryAlert({ children, onRetry }: { children: ReactNode; onRetry?: () => void }) {
  return (
    <div
      role="alert"
      className="mt-6 flex items-center justify-between gap-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/25 dark:bg-red-500/10 dark:text-red-400"
    >
      <span>{children}</span>
      {onRetry && (
        <button type="button" onClick={() => onRetry()} className="shrink-0 font-medium underline">
          Retry
        </button>
      )}
    </div>
  );
}

export function ErrorNotice({ children }: { children: ReactNode }) {
  return (
    <div
      role="alert"
      className="my-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/25 dark:bg-red-500/10 dark:text-red-400"
    >
      {children}
    </div>
  );
}

// One tinted pill per state. The leading dot is decorative: it makes the
// column scannable at a glance without adding text the reader has to parse.
const RUN_STATE_STYLES: Record<string, { badge: string; dot: string }> = {
  succeeded: {
    badge:
      'bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-500/10 dark:text-emerald-400 dark:ring-emerald-500/25',
    dot: 'bg-emerald-500',
  },
  failed: {
    badge:
      'bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-500/10 dark:text-red-400 dark:ring-red-500/25',
    dot: 'bg-red-500',
  },
  running: {
    badge:
      'bg-blue-50 text-blue-700 ring-blue-600/20 dark:bg-blue-500/10 dark:text-blue-400 dark:ring-blue-500/25',
    dot: 'bg-blue-500',
  },
  queued: {
    badge:
      'bg-gray-100 text-gray-600 ring-gray-500/20 dark:bg-white/5 dark:text-gray-400 dark:ring-white/15',
    dot: 'bg-gray-500 dark:bg-gray-400',
  },
  cancelled: {
    badge:
      'bg-gray-100 text-gray-600 ring-gray-500/20 dark:bg-white/5 dark:text-gray-400 dark:ring-white/15',
    dot: 'bg-gray-500 dark:bg-gray-400',
  },
};

const RUN_STATE_FALLBACK = RUN_STATE_STYLES.queued;

export function RunState({ state, quiet = false }: { state: string; quiet?: boolean }) {
  const style = RUN_STATE_STYLES[state] ?? RUN_STATE_FALLBACK;
  if (quiet) {
    // In a list the row is already the frame: the dot carries the colour and
    // the word stays grey, so a column of states reads as one quiet line each.
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-gray-500 dark:text-gray-400">
        <span aria-hidden className={`h-1.5 w-1.5 shrink-0 rounded-full ${style.dot}`} />
        {state}
      </span>
    );
  }
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${style.badge}`}
    >
      <span aria-hidden className={`h-1.5 w-1.5 shrink-0 rounded-full ${style.dot}`} />
      {state}
    </span>
  );
}

const DATE_FORMS = {
  // `Dec 10, 2026, 7:00:00 AM EST`: the long time style names the zone.
  exact: { dateStyle: 'medium', timeStyle: 'long' },
  // `Dec 10, 7:00 AM EST`, for a label without room for the year and seconds.
  short: {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  },
  // `12/10/2026`, the day alone, for a table column; the time is on hover.
  day: { year: 'numeric', month: 'numeric', day: 'numeric' },
} satisfies Record<string, Intl.DateTimeFormatOptions>;

export type DateForm = keyof typeof DATE_FORMS;

function readable(value: string | null | undefined): value is string {
  return Boolean(value) && Number.isFinite(Date.parse(value ?? ''));
}

/**
 * An instant in the viewer's local time, with its zone named, or in UTC when
 * `utc` is set. Every admin page formats its instants here: in English, or in
 * the administrator's language on a page that follows it and passes `locale`,
 * never in the browser's default language.
 *
 * Usage groups turns by UTC day and labels those days as UTC. An instant shown
 * here names its own zone, so it is not read as one of those days.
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
  const options: Intl.DateTimeFormatOptions = DATE_FORMS[form];
  return new Date(value).toLocaleString(locale, utc ? { ...options, timeZone: 'UTC' } : options);
}

/** What hovering a time shows: its exact local time, and the same instant in UTC below it. */
export function timeTitle(value: string | null | undefined, locale?: string): string | undefined {
  if (!readable(value)) return undefined;
  return `${dateTime(value, { locale })}\n${dateTime(value, { locale, utc: true })}`;
}

/**
 * An instant on an admin page: what `children` says (a relative time or a
 * shorter form), or else the exact local time. Hovering it shows the exact
 * local time and UTC. `fallback` stands in for a missing or unreadable one.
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
 * An instant in a details view, which has room for both readings: the exact
 * local time, and the same instant in UTC on the line below. Elsewhere the UTC
 * reading is on hover only, which touch, keyboard and screen-reader users do
 * not reach; here they can read it to match a log kept in UTC.
 */
export function TimeWithUtc({ value }: { value: string | null | undefined }) {
  if (!readable(value)) return <Time value={value} />;
  return (
    <>
      <Time value={value} />
      <span className="block text-xs text-gray-500 dark:text-gray-400">
        {dateTime(value, { utc: true })}
      </span>
    </>
  );
}

/**
 * How long ago, as the short label a list row can afford: `4m ago`, `5h ago`,
 * `3d ago`, then the local calendar day. The exact instant belongs on hover.
 */
export function ago(value: string | null | undefined, now: number = Date.now()): string {
  const time = Date.parse(value ?? '');
  if (!Number.isFinite(time)) return 'Unavailable';
  const minutes = Math.floor(Math.max(0, now - time) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(time).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

/**
 * A count as the English admin pages say it, `1,234`, whatever the browser's
 * language: like {@link dateTime}, never in the host locale's default, which
 * would read `1.234` on a German browser beside English words.
 */
export function number(value: number | null | undefined): string {
  // Any finite number is shown, including a negative one. Hiding a value the
  // code produced behind "Unavailable" is how a wrong count goes unnoticed.
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('en-US')
    : 'Unavailable';
}
