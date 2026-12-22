import type { ReactNode } from 'react';

// What the admin pages are drawn with: flat tables on the page itself, a strip
// of headline figures, underlined view tabs and one row of filters. A page
// takes these in place of a card frame around each block, so every admin page
// reads the same way.

/** A page's blocks, one under another. */
export const PAGE_STACK = 'flex flex-col gap-6';

/** A page's first row: its heading, with its actions at the far end. */
export const PAGE_HEAD = 'flex flex-wrap items-start gap-x-6 gap-y-3';

/** The actions beside a page heading or a section heading. */
export const HEAD_ACTIONS = 'ml-auto flex flex-wrap items-center gap-2';

/** One row of filters: a search field, selects, and a count at the far end. */
export const FILTER_ROW = 'flex flex-wrap items-center gap-x-3 gap-y-2';

/** A section's heading inside a page. */
export const SECTION_HEADING = 'text-sm font-semibold leading-6 text-foreground';

/** A line of small print under a table or a figure. */
export const FINE_PRINT = 'text-xs leading-5 text-secondary';

/** The box a wide table scrolls sideways in, so the page never does. */
export const TABLE_SCROLL = 'overflow-x-auto';

/** A table drawn on the page: no frame, a hairline under each row. */
export const DATA_TABLE = 'w-full border-separate border-spacing-0 text-left text-sm leading-5';
export const DATA_TH =
  'h-9 whitespace-nowrap border-b border-border px-3 text-xs font-medium text-secondary';
export const DATA_TD = 'border-b border-border/60 px-3 py-2.5 align-middle';
/** A body row: its last one has no hairline, and it tints under the pointer. */
export const DATA_ROW = 'transition-colors hover:bg-surface-muted/50 [&:last-child>*]:border-b-0';
/** A column of numbers: right-aligned, with digits of one width. */
export const NUMERIC = 'text-right tabular-nums';

const DOT_INK = {
  good: 'bg-status-success',
  active: 'bg-status-info',
  warning: 'bg-status-warning',
  bad: 'bg-status-error',
  off: 'bg-border-strong',
} as const;
export type StatusTone = keyof typeof DOT_INK;

/**
 * A state in words, with a dot in front that repeats it in colour. The words
 * carry the state; the dot is hidden from a screen reader.
 */
export function Status({ tone, children }: { tone: StatusTone; children: ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-2 ${tone === 'off' ? 'text-secondary' : ''}`}>
      <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT_INK[tone]}`} />
      {children}
    </span>
  );
}

/**
 * A thin bar for a share of a whole, such as CPU in use. It is decoration for
 * the figure beside it, which the caller writes out, so it is hidden from a
 * screen reader.
 */
export function Meter({ share, className = 'w-14' }: { share: number; className?: string }) {
  const percent = Math.max(0, Math.min(100, Math.round(share * 100)));
  return (
    <span
      aria-hidden="true"
      className={`inline-block h-1 overflow-hidden rounded-full bg-border align-middle ${className}`}
    >
      <span className="block h-full rounded-full bg-muted" style={{ width: `${percent}%` }} />
    </span>
  );
}

/** A strip of headline figures, divided by hairlines, with no frame. */
export function StatStrip({ label, children }: { label: string; children: ReactNode }) {
  return (
    <dl
      aria-label={label}
      className="grid grid-cols-2 gap-y-5 sm:grid-cols-[repeat(auto-fit,minmax(9rem,1fr))]"
    >
      {children}
    </dl>
  );
}

/** One headline figure: what it counts, the figure, and a note under it. */
export function Stat({
  label,
  value,
  unit,
  note,
}: {
  label: ReactNode;
  value: ReactNode;
  unit?: ReactNode;
  note?: ReactNode;
}) {
  return (
    <div className="border-l border-border px-5 first:border-l-0 first:pl-0 max-sm:odd:border-l-0 max-sm:odd:pl-0">
      <dt className="text-xs leading-5 text-secondary">{label}</dt>
      <dd className="mt-1">
        <span className="text-2xl font-semibold leading-8 tracking-[-0.02em] tabular-nums text-foreground">
          {value}
        </span>
        {unit ? <span className="ml-1.5 text-xs text-secondary">{unit}</span> : null}
        {note ? <span className="mt-1 block text-xs leading-5 text-secondary">{note}</span> : null}
      </dd>
    </div>
  );
}

/** The row a page's view tabs sit in, with a hairline under it. */
export const VIEW_TABS = 'flex flex-wrap gap-x-5 border-b border-border';
/**
 * One view tab. The current one is marked by `aria-current="page"` on a link
 * or `aria-selected="true"` on a tab, and takes the underline from either.
 */
export const VIEW_TAB =
  '-mb-px inline-flex min-h-11 items-center border-b-2 border-transparent text-sm text-secondary transition-colors hover:text-foreground aria-[current=page]:border-foreground aria-[current=page]:font-medium aria-[current=page]:text-foreground aria-selected:border-foreground aria-selected:font-medium aria-selected:text-foreground';

/** A quiet filter chip, for a quick view with its count. Pressed when chosen. */
export const QUICK_VIEW =
  'inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm text-secondary transition-colors hover:bg-surface-hover hover:text-foreground aria-pressed:bg-surface-muted aria-pressed:font-medium aria-pressed:text-foreground';
