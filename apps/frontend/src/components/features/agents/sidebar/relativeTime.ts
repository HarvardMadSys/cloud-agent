import { elapsedLabel } from '@/lib/elapsedLabel';
import type { Translator } from '@/lib/i18n/translate';

const WEEK = 7 * 24 * 60 * 60_000;

/**
 * When a conversation last moved, as the short label a list row can afford: `3m`, `2h`, `5d`, then
 * a calendar date. Null when unknown. The `ago` form is a phrase such as `3m ago`.
 */
export function activityLabel(
  iso: string | null | undefined,
  now: number,
  t: Translator,
  form: 'short' | 'ago' = 'short',
): string | null {
  const time = Date.parse(iso ?? '');
  if (!Number.isFinite(time)) return null;
  const elapsed = Math.max(0, now - time);
  if (elapsed < WEEK) return elapsedLabel(elapsed, t, form);
  const date = new Date(time);
  const vars = { year: date.getFullYear(), month: date.getMonth() + 1, day: date.getDate() };
  return date.getFullYear() === new Date(now).getFullYear()
    ? t('sidebar.dateThisYear', vars)
    : t('sidebar.dateOtherYear', vars);
}
