'use client';

// The legend under a share bar: one row per slice, hover synced with the bar.
// Adapted from dsh-context `sliceList.tsx` / `tokenRows.ts` (Apache-2.0,
// commit 32982aa). A row may carry no share at all ("not recorded"): it has no
// segment, and is never drawn as 0%.

import { TERM_CLASS } from '@/components/ui/Term';

export interface SliceRow {
  key: string;
  bg: string;
  label: string;
  /** e.g. "12.3k"; empty when nothing is known. */
  count: string;
  /** e.g. "34%"; null when the row has no share. */
  pct: string | null;
  /** What the row counts, on hover; its label is then underlined with dots. */
  tip?: string;
  dim?: boolean;
}

export function SliceList({
  rows,
  hoverKey,
  onHoverKey,
  label,
}: {
  rows: SliceRow[];
  hoverKey?: string | null;
  onHoverKey?: (key: string | null) => void;
  label: string;
}) {
  return (
    <ul aria-label={label} className="mt-3 divide-y divide-border/60 text-[13px]">
      {rows.map((row) => (
        <li
          key={row.key}
          title={row.tip}
          onMouseEnter={() => onHoverKey?.(row.key)}
          onMouseLeave={() => onHoverKey?.(null)}
          className={`flex items-center justify-between gap-3 py-1.5 transition-colors duration-[var(--ui-duration-fast)] ${
            hoverKey === row.key ? 'bg-surface-hover' : ''
          } ${row.dim ? 'opacity-60' : ''}`}
        >
          <span className="flex min-w-0 items-center gap-2.5 text-foreground">
            <span
              aria-hidden="true"
              className={`h-2 w-2 shrink-0 rounded-sm ${row.pct === null ? 'border border-dashed border-muted bg-transparent' : row.bg}`}
            />
            <span className={row.tip ? `truncate ${TERM_CLASS}` : 'truncate'}>{row.label}</span>
          </span>
          <span className="shrink-0 tabular-nums text-foreground">
            {row.count}
            {row.pct !== null ? (
              <span className="ml-3 inline-block min-w-[2.75rem] text-right text-muted">
                {row.pct}
              </span>
            ) : null}
          </span>
        </li>
      ))}
    </ul>
  );
}
