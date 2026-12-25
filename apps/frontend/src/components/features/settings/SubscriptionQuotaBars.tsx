'use client';

import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import type {
  SubscriptionQuotaStatus,
  SubscriptionQuotaWindow,
  SubscriptionSnapshot,
} from '@/lib/api/subscriptionLogins';
import {
  effectiveQuotaStatus,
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
  const remaining = remainingQuotaPercent(win.used_percent);
  const resetText = formatQuotaReset(win.resets_at, nowMs, t, locale);
  const statusText = t(STATUS_LABEL[status]);
  const valueText =
    remaining !== null ? t('subscription.quotaLeft', { percent: remaining }) : statusText;
  const barWidth = remaining !== null ? remaining : status === 'rejected' ? 0 : 100;
  const ariaLabel =
    remaining !== null
      ? t('subscription.quotaBarLabel', { window: win.label, percent: remaining })
      : t('subscription.quotaBarStatusLabel', { window: win.label, status: statusText });

  return (
    <div className="flex flex-col gap-1 sm:grid sm:grid-cols-[minmax(2.5rem,auto)_1fr_minmax(13.5rem,auto)] sm:items-center sm:gap-x-3">
      <span className="text-xs font-medium leading-4 tabular-nums text-secondary">{win.label}</span>
      <div
        role="progressbar"
        aria-label={ariaLabel}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={remaining ?? undefined}
        className="h-1.5 w-full overflow-hidden rounded-full bg-surface-hover"
      >
        <div
          style={{ width: `${barWidth}%` }}
          className={`h-full rounded-full transition-[width] duration-smooth ease-spring-smooth ${BAR_FILL[status]}`}
        />
      </div>
      <div className="flex flex-wrap items-center gap-x-1.5 text-xs leading-4 tabular-nums sm:justify-end">
        <span className={`font-medium ${VALUE_INK[status]}`}>{valueText}</span>
        {resetText ? (
          <>
            <span aria-hidden="true" className="text-muted">
              ·
            </span>
            <span className="text-muted">{resetText}</span>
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
  const [liveNow, setLiveNow] = useState(() => now ?? Date.now());

  useEffect(() => {
    if (now !== undefined) return;
    const timer = window.setInterval(() => setLiveNow(Date.now()), TICK_MS);
    return () => window.clearInterval(timer);
  }, [now]);

  if (!snapshot.windows.length) return null;

  const nowMs = now ?? liveNow;
  const updatedText = formatSnapshotUpdated(snapshot.updated_at, nowMs, t);

  return (
    <div className="space-y-2 rounded-lg bg-surface-muted/70 px-3 py-2.5">
      {snapshot.windows.map((win) => (
        <QuotaWindowRow key={win.id} win={win} nowMs={nowMs} t={t} locale={locale} />
      ))}
      {updatedText ? (
        <div className="flex justify-end pt-0.5">
          <span className="text-xs leading-4 tabular-nums text-muted">{updatedText}</span>
        </div>
      ) : null}
    </div>
  );
}
