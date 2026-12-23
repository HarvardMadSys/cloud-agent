'use client';

import { useT } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';

const STEP = 'ui-button ui-button-secondary ui-button-held h-9';

/**
 * Which rows of a list read by their place in it are on screen, with Previous and Next. Nothing
 * for a list that fits on one page.
 */
export function OffsetPager({
  offset,
  size,
  total,
  busy = false,
  label,
  onMove,
}: {
  offset: number;
  /** Rows on a page. */
  size: number;
  total: number;
  /** While a page is read, neither button acts; both keep the focus. */
  busy?: boolean;
  /** Says `{from}–{to} of {total}` in words for what the list has. */
  label: TranslationKey;
  onMove: (offset: number) => void;
}) {
  const t = useT();
  if (offset === 0 && total <= size) return null;
  const step = (name: TranslationKey, to: number, last: boolean) => (
    <button
      type="button"
      className={STEP}
      aria-disabled={busy || last}
      onClick={() => {
        if (!busy && !last) onMove(to);
      }}
    >
      {t(name)}
    </button>
  );
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
      <span className="text-xs tabular-nums text-muted">
        {t(label, {
          from: Math.min(offset + 1, total),
          to: Math.min(offset + size, total),
          total,
        })}
      </span>
      <div className="flex gap-2">
        {step('adminAccounts.previous', Math.max(0, offset - size), offset === 0)}
        {step('adminAccounts.next', offset + size, offset + size >= total)}
      </div>
    </div>
  );
}
