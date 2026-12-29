'use client';

import { useLocale } from '@/components/providers';
import { APIError } from '@/lib/utils/errors';
import { USAGE_RANGE_PRESETS, type UsageRange, type UsageRangePreset } from '@/lib/api/ownerUsage';
import type { TranslationKey } from '@/lib/i18n/translate';
import { Select } from '@/components/ui/Select';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { rangeSpan } from '@/lib/api/usagePresent';

const RANGE_LABEL: Record<UsageRangePreset, TranslationKey> = {
  today: 'usage.range.today',
  '7d': 'usage.range.7d',
  '30d': 'usage.range.30d',
  all: 'usage.range.all',
};

const BUCKET_NOTE: Record<UsageRange['bucket'], TranslationKey> = {
  day: 'usage.range.bucket.day',
  week: 'usage.range.bucket.week',
  month: 'usage.range.bucket.month',
};

/** Refusals the server types, in the reader's words. */
const ERROR_KEY: Partial<Record<string, TranslationKey>> = {
  usage_query_too_large: 'usage.error.tooLarge',
  usage_response_too_large: 'usage.error.responseTooLarge',
  usage_temporarily_unavailable: 'usage.error.unavailable',
};

/**
 * What a failed read says, as a key translated when shown. The server's own message is English
 * prose for logs and is never shown.
 */
export function errorKey(cause: unknown): TranslationKey {
  if (!(cause instanceof APIError)) return 'usage.loadError';
  const key = ERROR_KEY[cause.code];
  if (key) return key;
  return cause.statusCode === 503 ? 'usage.error.unavailable' : 'usage.loadError';
}

/** A group's last row when its list has more to read, on `ShowMore`. */
export const MORE_ROW = 'min-h-11 bg-surface px-4 text-[13px]';

/** A list row, which `ShowMore` focuses when it was the first of the last page. */
export const LIST_ROW = 'ui-focus-ring -outline-offset-2 bg-surface px-4 py-3';

/** Under a group: a state of its figures, such as readings that are missing. */
export const FOOTNOTE = 'max-w-2xl text-pretty px-4 text-[13px] leading-5 text-muted';

export function LoadError({
  error,
  busy,
  onRetry,
}: {
  error: TranslationKey;
  busy?: boolean;
  onRetry: () => void;
}) {
  const { t } = useLocale();
  return (
    <RetryNotice
      className="min-h-[3.25rem] justify-between bg-surface px-4 py-2.5 text-[13px] leading-5"
      message={t(error)}
      busy={busy}
      onRetry={onRetry}
    />
  );
}

export function RangeSelect({
  id,
  value,
  onChange,
}: {
  id: string;
  value: UsageRangePreset;
  onChange: (value: UsageRangePreset) => void;
}) {
  const { t } = useLocale();
  return (
    <Select
      id={id}
      value={value}
      onValueChange={onChange}
      aria-label={t('usage.range.label')}
      className="ui-input w-40 text-[13px]"
      options={USAGE_RANGE_PRESETS.map((preset) => ({
        value: preset,
        label: t(RANGE_LABEL[preset]),
      }))}
    />
  );
}

/** What interval the numbers cover, in UTC days, and what one bar of the chart stands for. */
export function RangeSpan({ period }: { period: UsageRange | null | undefined }) {
  const { t, locale } = useLocale();
  if (!period) return null;
  const span = rangeSpan(period, locale);
  let text: string;
  if (period.preset === 'all') {
    text = period.first_record_at
      ? t('usage.range.allSince', { since: span.since })
      : t('usage.range.allEmpty');
  } else {
    text = t('usage.range.span', span);
  }
  return (
    <p>
      {text} {t(BUCKET_NOTE[period.bucket])}
    </p>
  );
}
