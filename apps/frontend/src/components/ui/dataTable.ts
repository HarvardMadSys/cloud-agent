// How every data table is drawn: flat on the page, a hairline under its head and each row, small
// quiet headings. `TableScroll` is the box one sits in when it can be wider than its page.
// `dataTables.test.ts` fails for a table drawn another way.

/** A table drawn on the page: no frame, a hairline under each row. */
export const DATA_TABLE = 'w-full border-separate border-spacing-0 text-left text-sm leading-5';
export const DATA_TH =
  'h-9 whitespace-nowrap border-b border-border px-3 text-xs font-medium text-secondary';
export const DATA_TD = 'border-b border-border/60 px-3 py-2.5 align-middle';
/** A cell one button fills: the button has the row's height, so all of it can be pressed. */
export const DATA_TD_BUTTON = 'border-b border-border/60 px-3 py-0 align-middle';
/** A body row: its last one has no hairline, and it tints under the pointer. */
export const DATA_ROW = 'transition-colors hover:bg-surface-muted/50 [&:last-child>*]:border-b-0';
/** A column of numbers: right-aligned, with digits of one width. */
export const NUMERIC = 'text-right tabular-nums';

/**
 * The first column, where it stays in view while the table scrolls sideways. Cells pass under it,
 * so each of its cells needs a ground: `bg-surface` in the head, `PINNED_GROUND` in a `group` row.
 */
export const PINNED = 'sticky left-0 z-10 shadow-[inset_-1px_0_0_rgb(var(--ui-border))]';
/** The page's colour, with `DATA_ROW`'s tint over it under the pointer. */
export const PINNED_GROUND =
  'bg-surface group-hover:bg-[linear-gradient(rgb(var(--ui-surface-muted)/0.5),rgb(var(--ui-surface-muted)/0.5))]';
