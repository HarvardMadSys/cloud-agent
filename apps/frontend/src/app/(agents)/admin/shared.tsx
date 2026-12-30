import type { ComponentProps } from 'react';
import * as dates from '@/components/features/admin/dates';
import { APIError } from '@/lib/utils/errors';
import { ScreenMessage } from '@/components/ui/ScreenMessage';
import * as times from './Time';

export { Time } from './Time';

// These three are for Measurements, where the seconds are part of what is measured. Every other
// page has them from `dates` and `Time`, without seconds unless it asks for them.
export { timeTitle } from '@/components/features/admin/dates';

export const dateTime: typeof dates.dateTime = (value, options) =>
  dates.dateTime(value, { seconds: true, ...options });

export const TimeWithUtc = (props: ComponentProps<typeof times.TimeWithUtc>) => (
  <times.TimeWithUtc seconds {...props} />
);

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
  return dates.listDay(new Date(time), now);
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
