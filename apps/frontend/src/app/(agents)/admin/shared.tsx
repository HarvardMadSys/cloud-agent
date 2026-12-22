import type { ReactNode } from 'react';
import { APIError } from '@/lib/utils/errors';

export function accessDenied(error: unknown): boolean {
  return error instanceof APIError && (error.statusCode === 401 || error.statusCode === 403);
}

export const CARD = 'ui-card rounded-2xl';
export const BUTTON = 'ui-button ui-button-secondary';
export const DANGER_BUTTON = 'ui-button ui-button-danger';
export const TOOLBAR_SELECT = 'ui-input px-3 transition-colors hover:border-accent';
export const ICON_BUTTON = 'ui-icon-button ui-button-ghost shrink-0';
export const INPUT = 'ui-input w-full placeholder:text-muted';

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
      <p className="text-sm text-secondary">{message}</p>
    </div>
  );
}

/** The button under a paged list that reads its next page; it says Loading… while one is read. */
export function LoadMore({
  children,
  loading,
  onClick,
  className,
}: {
  children: ReactNode;
  loading: boolean;
  onClick: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={className ? `${BUTTON} ${className}` : BUTTON}
      disabled={loading}
      onClick={() => onClick()}
    >
      {loading ? 'Loading…' : children}
    </button>
  );
}

/** Without `onRetry` it shows no button, as a settings form does once it holds what it read. */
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

const RUN_STATE_STYLES: Record<string, { badge: string; dot: string }> = {
  succeeded: {
    badge:
      'bg-emerald-50 text-status-success ring-emerald-600/20 dark:bg-emerald-500/10 dark:ring-emerald-500/25',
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
 * hover.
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

/** `4m ago`, `5h ago`, `3d ago`, then the local calendar day. */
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
  return formatter('en-US', 'monthDay', false).format(time);
}

const ENGLISH_NUMBER = new Intl.NumberFormat('en-US');

/** `1,234`, never in the browser's own locale, which would read `1.234` beside English words. */
export function number(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? ENGLISH_NUMBER.format(value)
    : 'Unavailable';
}
