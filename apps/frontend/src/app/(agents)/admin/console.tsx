import type { ReactNode } from 'react';

import { StatusLine } from '@/components/ui/ErrorText';

import { CopyableId } from './CopyableId';

// What the admin pages are drawn with: flat tables (`components/ui/dataTable.ts`), a strip
// of headline figures, underlined view tabs and one row of filters. A page
// takes these in place of a card frame around each block, so every admin page
// reads the same way.

/** A page's blocks, one under another. */
export const PAGE_STACK = 'flex flex-col gap-6';

/** One row of filters: a search field, selects, and a count at the far end. */
export const FILTER_ROW = 'flex flex-wrap items-center gap-x-3 gap-y-2';

/** A line of small print under a table or a figure. */
export const FINE_PRINT = 'text-xs leading-5 text-secondary';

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

/** A quiet filter chip, for a quick view with its count. Pressed when chosen. */
export const QUICK_VIEW =
  'ui-press inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm text-secondary hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11 aria-pressed:bg-surface-muted aria-pressed:font-medium aria-pressed:text-foreground';

// A detail page (one account, one sandbox, one turn) is drawn the same way: a
// `PageHeader` with the thing's name, its state and its actions; its `Facts` as
// rows; then a `Section` each, under a hairline.

/** States under a heading, each with what it is the state of. */
export const HEAD_STATES = 'flex flex-wrap items-center gap-x-6 gap-y-1 text-sm leading-5';
export const HEAD_STATE = 'flex min-w-0 items-center gap-2';

/**
 * What a detail page says under its title, as its `PageHeader`'s children, in this order: the
 * thing's states, its id, then anything else.
 */
export function DetailLines({
  states,
  id,
  idName,
  children,
}: {
  /** The thing's state, as `Status`, and anything said beside it. */
  states?: ReactNode;
  id?: string;
  /** What the id is called, such as "turn ID". When given, a button copies the id. */
  idName?: string;
  children?: ReactNode;
}) {
  return (
    <>
      {states ? <div className={`mt-2 ${HEAD_STATES}`}>{states}</div> : null}
      {id && idName ? <CopyableId value={id} name={idName} /> : null}
      {id && !idName ? (
        <p className="mt-1 break-all font-mono text-xs leading-5 text-muted">{id}</p>
      ) : null}
      {children}
    </>
  );
}

/** A link in a fact's value, a table cell or a line of text, to the page of what it names. */
export const DETAIL_LINK = 'ui-focus-ring rounded-sm text-accent hover:underline';
/** The same, for an ID. */
export const ID_LINK = `font-mono text-xs ${DETAIL_LINK}`;

/** A line a page, a form or a panel says about itself, in the warning ink. */
export const WARNING_TEXT = 'text-sm leading-6 text-status-warning';

/**
 * What a page, a form or a list says about a read or a change, as text on the
 * page: an error in the error ink, with its mark, and announced at once, a
 * warning in the warning ink, anything else quietly. With nothing to say it
 * draws nothing.
 */
export function Notice({
  error = false,
  warning,
  className = '',
  children,
}: {
  error?: boolean;
  warning?: boolean;
  /** Its margins, where the page around it leaves no gap. */
  className?: string;
  children: ReactNode;
}) {
  if (!children) return null;
  return (
    <StatusLine
      error={error}
      quietClassName={warning ? 'text-status-warning' : 'text-secondary'}
      className={`break-words text-sm leading-6 ${className}`}
    >
      {children}
    </StatusLine>
  );
}

/** The buttons under a form's rows. */
export const FORM_ACTIONS = 'flex flex-wrap items-center gap-2 pt-3';

/** The column a detail page's sections sit in: wide enough for a table. */
export const DETAIL_COLUMN = 'flex min-w-0 flex-col gap-9';

/** A value there is none of ("None", "Never", "Not measured"), set quietly. */
export const EMPTY_VALUE = 'text-muted';
