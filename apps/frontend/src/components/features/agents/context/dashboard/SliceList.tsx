'use client';

// The legend under a share bar, its hover synced with the bar. Adapted from bowenliang123/dsh-
// context `sliceList.tsx` / `tokenRows.ts` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001).

import { TERM_CLASS } from '@/components/ui/Term';

export interface SliceRow {
  key: string;
  bg: string;
  label: string;
  count: string;
  /** Null when the row has no share: it is dimmed and never drawn as 0%. */
  pct: string | null;
  /** What the row counts, on hover; its label is then underlined with dots. */
  tip?: string;
}

export function SliceList({
  rows,
  hoverKey,
  onHoverKey,
  label,
}: {
  rows: SliceRow[];
  hoverKey: string | null;
  onHoverKey: (key: string | null) => void;
  label: string;
}) {
  return (
    <ul aria-label={label} className="mt-2 text-[13px]">
      {rows.map((row) => (
        <li
          key={row.key}
          title={row.tip}
          onMouseEnter={() => onHoverKey(row.key)}
          onMouseLeave={() => onHoverKey(null)}
          className={`-mx-2 rounded-md px-2 transition-colors ${
            hoverKey === row.key ? 'bg-surface-hover' : ''
          }`}
        >
          <div className="flex min-h-9 items-center gap-2 border-b border-border">
            <span
              aria-hidden="true"
              className={`h-2 w-2 shrink-0 rounded-sm ${row.pct === null ? 'border border-dashed border-muted' : row.bg}`}
            />
            <span
              className={`min-w-0 flex-1 truncate ${row.pct === null ? 'text-secondary' : 'text-foreground'}`}
            >
              <span className={row.tip ? TERM_CLASS : undefined}>{row.label}</span>
            </span>
            <span
              className={`shrink-0 tabular-nums ${row.pct === null ? 'text-muted' : 'text-foreground'}`}
            >
              {row.count}
            </span>
            {row.pct === null ? null : (
              <span className="w-10 shrink-0 text-right tabular-nums text-secondary">
                {row.pct}
              </span>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}
