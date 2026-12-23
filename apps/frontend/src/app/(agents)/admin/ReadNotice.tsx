'use client';

import { useT } from '@/components/providers/LocaleProvider';
import { RetryNotice } from '@/components/ui/RetryNotice';

/** Not every reason ends as a sentence does, and another one follows it. */
const ended = (reason: string) => (/[.!?…。！？]$/.test(reason) ? reason : `${reason}.`);

/**
 * Why a read of the page failed, and the button that reads again. Where the page still shows the
 * answer from before, it says so. Nothing while `error` is null.
 *
 * A read that repeats by itself has no Retry to offer; its page says what it is doing instead.
 */
export function ReadNotice({
  error,
  stale = false,
  what,
  onRetry,
  label = 'Retry',
  translated = false,
  className = '',
}: {
  error: string | null;
  /** Whether what the page shows is from the previous read. */
  stale?: boolean;
  /** The rows that are from the previous read, such as `sessions`. */
  what?: string;
  onRetry?: () => void;
  /** A name for Retry on a page that has another one. */
  label?: string;
  /** On a page in the administrator's language; the others are in English. */
  translated?: boolean;
  className?: string;
}) {
  const t = useT();
  if (error === null) return null;
  const previous = translated
    ? t('adminAccounts.previousRead')
    : what
      ? `The ${what} below are from the previous read.`
      : 'What follows is from the previous read.';
  return (
    <RetryNotice
      className={`text-sm ${className}`}
      message={stale ? `${ended(error)} ${previous}` : error}
      label={translated ? undefined : label}
      onRetry={onRetry}
    />
  );
}
