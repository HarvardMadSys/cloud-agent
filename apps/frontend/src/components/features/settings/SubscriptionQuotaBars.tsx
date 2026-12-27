'use client';

import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import { onTick } from '@/lib/liveClock';
import type {
  SubscriptionQuotaStatus,
  SubscriptionQuotaWindow,
  SubscriptionSnapshot,
} from '@/lib/api/subscriptionLogins';
import {
  effectiveQuotaStatus,
  isWindowReset,
  formatQuotaReset,
  formatSnapshotUpdated,
  remainingQuotaPercent,
} from '@/lib/subscriptionQuotaFormat';
import type { Locale } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';

const TICK_MS = 60_000;

const BAR_FILL: Record<SubscriptionQuotaStatus, string> = {
  allowed: 'bg-emerald-500 dark:bg-emerald-400',
  warning: 'bg-amber-500 dark:bg-amber-400',
  rejected: 'bg-rose-500 dark:bg-rose-400',
};

const VALUE_INK: Record<SubscriptionQuotaStatus, string> = {
  allowed: 'text-foreground',
  warning: 'text-status-warning',
  rejected: 'text-status-error',
};

const STATUS_LABEL: Record<SubscriptionQuotaStatus, TranslationKey> = {
  allowed: 'subscription.quotaStatusAllowed',
  warning: 'subscription.quotaStatusWarning',
  rejected: 'subscription.quotaStatusRejected',
};

export function useQuotaClock(now?: number) {
  const [liveNow, setLiveNow] = useState(() => now ?? Date.now());
  useEffect(() => {
    if (now !== undefined) return;
    // Follow the shared, visibility-aware clock without redrawing every second.
    let last = Date.now();
    setLiveNow(last);
    return onTick(() => {
      const next = Date.now();
      if (Math.abs(next - last) < TICK_MS) return;
      last = next;
      setLiveNow(next);
    });
  }, [now]);
  return now ?? liveNow;
}

export function QuotaSummary({
  win,
  now,
  bar = false,
}: {
  win: SubscriptionQuotaWindow;
  now: number;
  bar?: boolean;
}) {
  const { t } = useLocale();
  const status = effectiveQuotaStatus(win, now);
  const percent = remainingQuotaPercent(win.used_percent);
  const value =
    percent === null || status === 'rejected'
      ? t(STATUS_LABEL[status])
      : t('subscription.quotaLeft', { percent });
  return (
    <span className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-xs tabular-nums">
      <span className="text-secondary">{win.label}</span>
      {bar && percent !== null && status !== 'rejected' ? (
        <span
          aria-hidden="true"
          className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-surface-hover sm:block"
        >
          <span
            className={`block h-full rounded-full ${BAR_FILL[status]}`}
            style={{ width: `${percent}%` }}
          />
        </span>
      ) : null}
      <span className={VALUE_INK[status]}>{value}</span>
    </span>
  );
}

function QuotaWindowRow({
  win,
  nowMs,
  t,
  locale,
}: {
  win: SubscriptionQuotaWindow;
  nowMs: number;
  t: Translator;
  locale: Locale;
}) {
  const status = effectiveQuotaStatus(win, nowMs);
  const expired = isWindowReset(win.resets_at, nowMs);
  const remaining = expired ? null : remainingQuotaPercent(win.used_percent);
  const resetText = formatQuotaReset(win.resets_at, nowMs, t, locale);
  const statusText = expired ? t('subscription.quotaPendingUpdate') : t(STATUS_LABEL[status]);
  const valueText =
    remaining !== null ? t('subscription.quotaLeft', { percent: remaining }) : statusText;
  const barWidth = remaining ?? 0;
  const ariaLabel =
    remaining !== null
      ? t('subscription.quotaBarLabel', { window: win.label, percent: remaining })
      : t('subscription.quotaBarStatusLabel', { window: win.label, status: statusText });

  return (
    <div className="grid grid-cols-[max-content_1fr] items-center gap-x-2 gap-y-1.5">
      <span className="text-xs font-medium leading-4 tabular-nums text-secondary">{win.label}</span>
      <div
        role="progressbar"
        aria-label={ariaLabel}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={remaining ?? undefined}
        className="col-span-2 row-start-2 h-1.5 w-full overflow-hidden rounded-full bg-surface-hover"
      >
        <div
          style={{ width: `${barWidth}%` }}
          className={`h-full rounded-full transition-[width] duration-smooth ease-spring-smooth ${BAR_FILL[status]}`}
        />
      </div>
      <div className="flex min-w-0 flex-wrap items-center justify-end gap-x-1.5 text-xs leading-4 tabular-nums">
        <span className={`font-medium ${VALUE_INK[status]}`}>{valueText}</span>
        {resetText ? (
          <>
            <span aria-hidden="true" className="text-muted">
              ·
            </span>
            <span className="text-secondary">{resetText}</span>
          </>
        ) : null}
      </div>
    </div>
  );
}

/**
 * Compact horizontal quota bars for one subscription snapshot: remaining allowance per window
 * (e.g. 5h, 7d), colour-coded by status, with reset countdowns and snapshot freshness.
 */
export function SubscriptionQuotaBars({
  snapshot,
  now,
}: {
  snapshot: SubscriptionSnapshot;
  /** Optional epoch ms override for deterministic testing and visual verification. */
  now?: number;
}) {
  const { locale, t } = useLocale();
  const nowMs = useQuotaClock(now);

  if (!snapshot.windows.length) return null;
  const updatedText = formatSnapshotUpdated(snapshot.updated_at, nowMs, t);

  return (
    <div className="space-y-3">
      {snapshot.windows.map((win) => (
        <QuotaWindowRow key={win.id} win={win} nowMs={nowMs} t={t} locale={locale} />
      ))}
      {updatedText ? (
        <div className="flex justify-end pt-0.5">
          <span className="text-xs leading-4 tabular-nums text-secondary">{updatedText}</span>
        </div>
      ) : null}
    </div>
  );
}
