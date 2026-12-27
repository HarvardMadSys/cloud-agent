import type {
  SubscriptionQuotaStatus,
  SubscriptionQuotaWindow,
  SubscriptionSnapshot,
} from '@/lib/api/subscriptionLogins';
import { elapsedLabel } from '@/lib/elapsedLabel';
import type { Locale } from '@/lib/i18n/locales';
import type { Translator } from '@/lib/i18n/translate';

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;
export const LOW_QUOTA_THRESHOLD_PERCENT = 20;

export interface ComposerQuotaNotice {
  tone: 'warning' | 'error';
  tag: string;
  note: string;
}

/** Clamp remaining percentage to [0, 100] integer, or null when utilization is unknown. */
export function remainingQuotaPercent(usedPercent: number | null): number | null {
  if (usedPercent === null || !Number.isFinite(usedPercent)) return null;
  return Math.min(100, Math.max(0, Math.round(100 - usedPercent)));
}

/** True when a window's reset timestamp is valid and already in the past. */
export function isWindowReset(resetsAt: string | null, nowMs: number): boolean {
  if (!resetsAt) return false;
  const targetMs = Date.parse(resetsAt);
  return !Number.isNaN(targetMs) && targetMs <= nowMs;
}

/**
 * Effective display status for a quota window: resets to `allowed` once `resets_at` has passed;
 * otherwise escalates `0%` left to `rejected` and `<= 20%` left to `warning`.
 */
export function effectiveQuotaStatus(
  win: SubscriptionQuotaWindow,
  nowMs: number,
): SubscriptionQuotaStatus {
  if (isWindowReset(win.resets_at, nowMs)) return 'allowed';
  const remaining = remainingQuotaPercent(win.used_percent);
  if (win.status === 'rejected' || remaining === 0) return 'rejected';
  if (
    win.status === 'warning' ||
    (remaining !== null && remaining <= LOW_QUOTA_THRESHOLD_PERCENT)
  ) {
    return 'warning';
  }
  return 'allowed';
}

function formatWeekdayTime(targetMs: number, locale: Locale): string {
  const date = new Date(targetMs);
  const tag = locale === 'zh-CN' ? 'zh-CN' : 'en-US';
  const weekday = new Intl.DateTimeFormat(tag, { weekday: 'short' }).format(date);
  const time = new Intl.DateTimeFormat(tag, {
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(date);
  return `${weekday} ${time}`;
}

/** Format an ISO-8601 UTC reset timestamp as a countdown, weekday time, or "Reset". */
export function formatQuotaReset(
  resetsAt: string | null,
  nowMs: number,
  t: Translator,
  locale: Locale = 'en',
): string | null {
  if (!resetsAt) return null;
  const targetMs = Date.parse(resetsAt);
  if (Number.isNaN(targetMs)) return null;
  const diffMs = targetMs - nowMs;
  if (diffMs <= 0) return t('subscription.quotaReset');
  if (diffMs < MINUTE_MS) return t('subscription.quotaResetsSoon');
  if (diffMs < DAY_MS) {
    const totalMinutes = Math.floor(diffMs / MINUTE_MS);
    const hours = Math.floor(totalMinutes / 60);
    const minutes = totalMinutes % 60;
    if (hours > 0 && minutes > 0) {
      return t('subscription.quotaResetsInHoursMinutes', { hours, minutes });
    }
    if (hours > 0) return t('subscription.quotaResetsInHours', { hours });
    return t('subscription.quotaResetsInMinutes', { minutes });
  }
  return t('subscription.quotaResetsAt', { time: formatWeekdayTime(targetMs, locale) });
}

/** Format snapshot freshness ("Updated just now", "Updated 3m ago", etc.). */
export function formatSnapshotUpdated(
  updatedAt: string | null | undefined,
  nowMs: number,
  t: Translator,
): string | null {
  if (!updatedAt) return null;
  const updatedMs = Date.parse(updatedAt);
  if (Number.isNaN(updatedMs)) return null;
  const age = elapsedLabel(Math.max(0, nowMs - updatedMs), t, 'ago');
  return t('subscription.quotaUpdated', { age });
}

/**
 * Return the actively blocking rate-limited window (rejected or 0% left with a future reset
 * timestamp), choosing the latest reset if multiple windows are limited.
 */
export function activeCooldownWindow(
  snapshot: SubscriptionSnapshot | null | undefined,
  nowMs: number = Date.now(),
): SubscriptionQuotaWindow | null {
  if (!snapshot?.windows.length) return null;
  let chosen: SubscriptionQuotaWindow | null = null;
  let latestMs = -Infinity;
  for (const win of snapshot.windows) {
    if (!win.resets_at) continue;
    const targetMs = Date.parse(win.resets_at);
    if (Number.isNaN(targetMs) || targetMs <= nowMs) continue;
    if (effectiveQuotaStatus(win, nowMs) !== 'rejected') continue;
    if (targetMs > latestMs) {
      latestMs = targetMs;
      chosen = win;
    }
  }
  return chosen;
}

/** Return the tightest active warning window (`status === 'warning'` or `<= 20%` left). */
export function activeWarningWindow(
  snapshot: SubscriptionSnapshot | null | undefined,
  nowMs: number = Date.now(),
): SubscriptionQuotaWindow | null {
  if (!snapshot?.windows.length) return null;
  let chosen: SubscriptionQuotaWindow | null = null;
  let lowest = Infinity;
  for (const win of snapshot.windows) {
    if (effectiveQuotaStatus(win, nowMs) !== 'warning') continue;
    const remaining = remainingQuotaPercent(win.used_percent) ?? LOW_QUOTA_THRESHOLD_PERCENT + 1;
    if (remaining < lowest) {
      lowest = remaining;
      chosen = win;
    }
  }
  return chosen;
}

/** A primary limit for a compact row. Never compare expired windows or invent a percentage. */
export function quotaSummaryWindow(snapshot: SubscriptionSnapshot | undefined, nowMs: number) {
  const blocked = activeCooldownWindow(snapshot, nowMs);
  if (blocked) return blocked;
  let selected: SubscriptionQuotaWindow | undefined;
  let lowest = Infinity;
  for (const win of snapshot?.windows ?? []) {
    if (isWindowReset(win.resets_at, nowMs)) continue;
    if (win.status === 'rejected') return win;
    const remaining = remainingQuotaPercent(win.used_percent);
    if (remaining !== null && remaining < lowest) {
      selected = win;
      lowest = remaining;
    }
  }
  return selected;
}

export function accountPlanName(account: string, tier: string | null | undefined): string {
  const name = tier?.trim();
  if (!name) return account;
  return name.toLowerCase().includes(account.toLowerCase()) ? name : `${account} ${name}`;
}

/** Quiet cooldown label ("Limit reached · Resets in 48m") when a snapshot is actively limited. */
export function formatCooldownLabel(
  snapshot: SubscriptionSnapshot | null | undefined,
  t: Translator,
  locale: Locale = 'en',
  nowMs: number = Date.now(),
): string | null {
  const win = activeCooldownWindow(snapshot, nowMs);
  if (!win) return null;
  const reset = formatQuotaReset(win.resets_at, nowMs, t, locale);
  return reset ? t('subscription.cooldownTag', { reset }) : null;
}

/**
 * Concise composer notice for a subscription plan: null while healthy, warning when a window is
 * `<= 20%` left or `warning`, and error when a window is actively limited with a future reset.
 */
export function formatComposerQuotaNotice(
  snapshot: SubscriptionSnapshot | null | undefined,
  t: Translator,
  locale: Locale = 'en',
  nowMs: number = Date.now(),
): ComposerQuotaNotice | null {
  const limited = activeCooldownWindow(snapshot, nowMs);
  if (limited) {
    const reset = formatQuotaReset(limited.resets_at, nowMs, t, locale);
    if (reset) {
      return {
        tone: 'error',
        tag: t('subscription.cooldownTag', { reset }),
        note: t('subscription.cooldownNote', { reset }),
      };
    }
  }
  const warning = activeWarningWindow(snapshot, nowMs);
  if (!warning) return null;
  const remaining = remainingQuotaPercent(warning.used_percent);
  if (remaining !== null) {
    return {
      tone: 'warning',
      tag: t('subscription.quotaLeft', { percent: remaining }),
      note: t('subscription.quotaLowNote', { percent: remaining }),
    };
  }
  return {
    tone: 'warning',
    tag: t('subscription.quotaStatusWarning'),
    note: t('subscription.quotaNearLimitNote'),
  };
}
