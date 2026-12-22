import { Children, type ReactNode } from 'react';

import { StatusLine } from '@/components/ui/ErrorText';

import { CopyableId } from './CopyableId';
import styles from './StatStrip.module.css';

// What the admin pages are drawn with: flat tables on the page itself, a strip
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
 * The box a wide table scrolls sideways in, so the page never does. It is positioned, so that a
 * label for screen readers in a column out of view is cut with that column.
 */
export const TABLE_SCROLL = 'relative overflow-x-auto';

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
 * carry the state; the dot is hidden from a screen reader, and out of the
 * baseline, so the words line up with the text beside them.
 */
export function Status({ tone, children }: { tone: StatusTone; children: ReactNode }) {
  return (
    <span className={`inline-flex items-baseline gap-2 ${tone === 'off' ? 'text-secondary' : ''}`}>
      <span
        aria-hidden="true"
        className={`h-1.5 w-1.5 shrink-0 self-center rounded-full ${DOT_INK[tone]}`}
      />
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

/** A strip of headline figures, divided by hairlines, with no frame. Its outline has no label. */
export function StatStrip({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className={styles.strip}>
      <dl
        aria-label={label}
        data-count={Children.toArray(children).length}
        className={styles.figures}
      >
        {children}
      </dl>
    </div>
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
    <div>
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

/** A quiet filter chip, for a quick view with its count. Pressed when chosen. */
export const QUICK_VIEW =
  'ui-press inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm text-secondary hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11 aria-pressed:bg-surface-muted aria-pressed:font-medium aria-pressed:text-foreground';

// A detail page (one account, one sandbox, one turn) is drawn the same way: a
// `PageHeader` with the thing's name, its state and its actions; its `Facts` as
// rows; then a `Section` each, under a hairline.

/** The cross in a button that takes something away. */
export function RemoveIcon({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      className={`shrink-0 ${className}`}
    >
      <path strokeLinecap="round" d="M4.5 4.5l7 7m0-7l-7 7" />
    </svg>
  );
}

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

/**
 * One row of a form on a detail page: its label and help on one side, its
 * control on the other, a hairline over every row but the first. The label
 * stays the control's own `<label>`, so the row is a plain block.
 */
export const FORM_ROW =
  'grid items-start gap-x-8 gap-y-2 border-t border-border/60 py-3.5 first:border-t-0 first:pt-1 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]';
export const FORM_LABEL = 'block text-sm text-secondary sm:pt-2';
/**
 * The same row where there is no room for the label beside the control, as in
 * one of two columns: the label over the control.
 */
export const FORM_STACK =
  'flex min-w-0 flex-col gap-1.5 border-t border-border/60 py-3.5 first:border-t-0 first:pt-1';
export const STACK_LABEL = 'block text-sm text-secondary';
export const FORM_HELP = 'text-xs leading-5 text-secondary';
/** The buttons under a form's rows. */
export const FORM_ACTIONS = 'flex flex-wrap items-center gap-2 pt-3';

/** The column a detail page's sections sit in: wide enough for a table. */
export const DETAIL_COLUMN = 'flex min-w-0 flex-col gap-9';

/** A value there is none of ("None", "Never", "Not measured"), set quietly. */
export const EMPTY_VALUE = 'text-muted';
