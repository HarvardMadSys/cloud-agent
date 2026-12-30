import type { ReactNode } from 'react';
import { dateTime, readable, timeTitle, utcTime } from '@/components/features/admin/dates';
import type { Locale } from '@/lib/i18n/locales';

/** `children` (an age or a shorter form), or else the moment in full. Hovering has `timeTitle`. */
export function Time({
  value,
  locale,
  seconds,
  fallback = 'Unavailable',
  className,
  children,
}: {
  value: string | null | undefined;
  locale?: Locale;
  seconds?: boolean;
  fallback?: string;
  className?: string;
  children?: ReactNode;
}) {
  if (!readable(value)) return <span className={className}>{fallback}</span>;
  return (
    <time dateTime={value} title={timeTitle(value, locale)} className={className}>
      {children ?? dateTime(value, { locale, seconds })}
    </time>
  );
}

/**
 * For a details view: touch, keyboard and screen-reader users cannot reach the UTC reading on
 * hover. It is left out where the local time is UTC.
 */
export function TimeWithUtc({
  value,
  seconds,
}: {
  value: string | null | undefined;
  /** Where they tell something, such as how long a turn took to start. */
  seconds?: boolean;
}) {
  if (!readable(value)) return <Time value={value} />;
  const utc = utcTime(value, { seconds });
  return (
    <>
      <Time value={value} seconds={seconds} />
      {utc === `${dateTime(value, { seconds })} UTC` ? null : (
        <span className="block text-xs text-muted">{utc}</span>
      )}
    </>
  );
}
