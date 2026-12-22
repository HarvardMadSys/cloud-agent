'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useEffect, useState, type RefObject } from 'react';
import { useLocale } from '@/components/providers';
import { APIError } from '@/lib/utils/errors';
import { USAGE_RANGE_PRESETS, type UsageRange, type UsageRangePreset } from '@/lib/api/ownerUsage';
import type { TranslationKey } from '@/lib/i18n/translate';
import { Select } from '@/components/ui/Select';
import { rangeSpan } from './usagePresent';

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
  if (!(cause instanceof APIError)) return 'settings.usage.loadError';
  const key = ERROR_KEY[cause.code];
  if (key) return key;
  return cause.statusCode === 503 ? 'usage.error.unavailable' : 'settings.usage.loadError';
}

// Hairlines drawn in the strip's one-pixel gaps: a background there would show as a grey block
// where the last row has fewer cells.
// The strip runs a pixel past its card, which cuts off the last column's line: it would double the
// card's own border.
const CELL_LINES =
  'shadow-[1px_0_0_0_rgb(var(--ui-border)),0_1px_0_0_rgb(var(--ui-border)),1px_1px_0_0_rgb(var(--ui-border))]';

export function StatStrip({ busy, children }: { busy?: boolean; children: React.ReactNode }) {
  return (
    <dl
      aria-busy={busy}
      className={`-mr-px grid grid-cols-[repeat(auto-fit,minmax(9.5rem,1fr))] gap-px bg-surface transition-opacity motion-reduce:transition-none ${busy ? 'opacity-60' : ''}`}
    >
      {children}
    </dl>
  );
}

/**
 * One figure of a strip. `unit` is set small beside its number and never broken
 * inside; `words` marks a value that is a phrase, set smaller than a number.
 */
export function Tile({
  label,
  value,
  unit,
  detail,
  words = false,
}: {
  label: string;
  value: string;
  unit?: string;
  detail?: string;
  words?: boolean;
}) {
  return (
    <div className={`min-w-0 bg-surface px-4 py-3.5 ${CELL_LINES}`}>
      <dt className="truncate text-[13px] leading-5 text-secondary">{label}</dt>
      <dd
        className={`mt-0.5 break-words leading-7 text-foreground ${
          words
            ? 'text-[15px] font-medium'
            : 'text-[1.375rem] font-semibold tracking-[-0.02em] tabular-nums'
        }`}
      >
        {value}
        {unit ? (
          <>
            {' '}
            <span className="whitespace-nowrap text-[13px] font-medium leading-none tracking-normal text-secondary">
              {unit}
            </span>
          </>
        ) : null}
      </dd>
      {detail ? (
        <dd title={detail} className="mt-0.5 text-pretty text-[13px] leading-5 text-secondary">
          {detail}
        </dd>
      ) : null}
    </div>
  );
}

/** A group's last row when its list has more to read: the whole row is the button. */
export const MORE_ROW =
  'ui-focus-ring -outline-offset-2 flex min-h-11 w-full items-center bg-surface px-4 text-left text-[13px] font-medium text-muted transition-colors hover:bg-surface-hover hover:text-foreground motion-reduce:transition-none aria-disabled:cursor-not-allowed aria-disabled:opacity-60';

/** A list row that takes focus by script only: see `useFocusAdded`. */
export const LIST_ROW = 'ui-focus-ring -outline-offset-2 bg-surface px-4 py-3';

export const SEGMENTED = 'inline-flex rounded-[10px] bg-surface-hover p-0.5';
export function segmentClass(selected: boolean): string {
  return `ui-focus-ring min-h-7 whitespace-nowrap rounded-lg px-2.5 text-[13px] font-medium transition-colors motion-reduce:transition-none [@media(pointer:coarse)]:min-h-11 ${
    selected ? 'bg-surface text-foreground shadow-xs' : 'text-muted hover:text-foreground'
  }`;
}

export const FOOTNOTE = 'max-w-2xl text-pretty px-4 text-[13px] leading-5 text-muted';

/**
 * When the last page is read, Show more goes, and focus moves to the first row that page added:
 * pass that row's `data-row` to the returned function. Focus the owner moved meanwhile stays.
 */
export function useFocusAdded(list: RefObject<HTMLElement>) {
  const [added, setAdded] = useState<string | null>(null);
  useEffect(() => {
    if (added === null) return;
    setAdded(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const rows = list.current?.querySelectorAll<HTMLElement>('[data-row]') ?? [];
    [...rows].find((row) => row.dataset.row === added)?.focus();
  }, [added, list]);
  return setAdded;
}

export function LoadError({ error, onRetry }: { error: TranslationKey; onRetry: () => void }) {
  const { t } = useLocale();
  return (
    <div
      role="alert"
      className="flex min-h-[3.25rem] flex-wrap items-center justify-between gap-x-3 gap-y-2 bg-surface px-4 py-2.5"
    >
      <ErrorText as="span" className="min-w-0 break-words text-[13px] leading-5">
        {t(error)}
      </ErrorText>
      <button
        type="button"
        onClick={onRetry}
        className="ui-button ui-button-secondary min-h-8 shrink-0 [@media(pointer:coarse)]:min-h-11"
      >
        {t('settings.usage.retry')}
      </button>
    </div>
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
      className="ui-input min-h-8 w-40 text-[13px] [@media(pointer:coarse)]:min-h-11"
      options={USAGE_RANGE_PRESETS.map((preset) => ({
        value: preset,
        label: t(RANGE_LABEL[preset]),
      }))}
    />
  );
}

/** What interval the numbers cover, in UTC days, and for a chart what one bar stands for. */
export function RangeNote({
  period,
  bars = true,
}: {
  period: UsageRange | null | undefined;
  bars?: boolean;
}) {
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
    <p role="note" className={FOOTNOTE}>
      {bars ? `${text} ${t(BUCKET_NOTE[period.bucket])}` : text}
    </p>
  );
}
