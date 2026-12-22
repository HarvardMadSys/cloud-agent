import Link from 'next/link';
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

/** The row a page's view tabs sit in, with a hairline under it. */
export const VIEW_TABS = 'flex flex-wrap gap-x-5 border-b border-border';
/**
 * One view tab. The current one is marked by `aria-current="page"` on a link
 * or `aria-selected="true"` on a tab, and takes the underline from either.
 */
export const VIEW_TAB =
  '-mb-px inline-flex min-h-11 items-center border-b-2 border-transparent text-sm text-secondary transition-colors hover:text-foreground aria-[current=page]:border-accent aria-[current=page]:font-medium aria-[current=page]:text-foreground aria-selected:border-accent aria-selected:font-medium aria-selected:text-foreground';

/** A quiet filter chip, for a quick view with its count. Pressed when chosen. */
export const QUICK_VIEW =
  'ui-press inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm text-secondary hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:min-h-11 aria-pressed:bg-surface-muted aria-pressed:font-medium aria-pressed:text-foreground';

// A detail page (one account, one sandbox, one turn) is drawn the same way: a
// head row with the thing's name, its state and its actions; its facts as
// label-and-value rows; then sections, each under a hairline.

/** The arrow in front of a way back. */
export function BackArrow() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      className="h-3.5 w-3.5 shrink-0"
    >
      <path d="m10 4-4 4 4 4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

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

/** The quiet way back to the list, over a detail page's heading. */
export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className="ui-focus-ring -my-2.5 inline-flex min-h-11 items-center gap-1 self-start rounded text-sm text-secondary transition-colors hover:text-foreground"
    >
      <BackArrow />
      {children}
    </Link>
  );
}

/** A word beside a detail page's name that says what the thing is, such as Admin. */
export const NAME_MARK = 'shrink-0 text-xs font-normal tracking-normal text-secondary';

/** States under a heading, each with what it is the state of. */
export const HEAD_STATES = 'flex flex-wrap items-center gap-x-6 gap-y-1 text-sm leading-5';
export const HEAD_STATE = 'flex min-w-0 items-center gap-2';

/**
 * A detail page's head: the way back, then one row with the `h1` that names
 * the thing and the page's actions at the far end. Under the name, in this
 * order: its states, its id, anything else said about it, and one line on what
 * the page is for. The heading is set in the type of `AdminPageHeader`'s.
 */
export function DetailHead({
  back,
  name,
  mark,
  states,
  id,
  idName,
  description,
  actions,
  children,
}: {
  back: ReactNode;
  name: ReactNode;
  /** A word beside the name, inside the heading. */
  mark?: ReactNode;
  /** The thing's state, as `Status`, and anything said beside it. */
  states?: ReactNode;
  id?: string;
  /** What the id is called, such as "turn ID". When given, a button copies the id. */
  idName?: string;
  description?: ReactNode;
  actions?: ReactNode;
  /** Lines between the id and the description. */
  children?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-2">
      {back}
      <div className={PAGE_HEAD}>
        <div className="min-w-0 flex-1 basis-80">
          <h1 className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1 text-[1.375rem] font-semibold leading-7 tracking-[-0.02em] text-foreground">
            <span className="min-w-0 break-words">{name}</span>
            {mark}
          </h1>
          {states ? <div className={`mt-2 ${HEAD_STATES}`}>{states}</div> : null}
          {id && idName ? <CopyableId value={id} name={idName} /> : null}
          {id && !idName ? (
            <p className="mt-1 break-all font-mono text-xs leading-5 text-muted">{id}</p>
          ) : null}
          {children}
          {description ? (
            <p className="mt-1 max-w-3xl text-sm leading-5 text-secondary">{description}</p>
          ) : null}
        </div>
        {actions ? <div className={HEAD_ACTIONS}>{actions}</div> : null}
      </div>
    </header>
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

/**
 * One section of a detail page: a heading with its actions at the far end, a
 * hairline, then its content. `aria-labelledby` names the region by its heading.
 */
export function Section({
  id,
  title,
  note,
  actions,
  children,
}: {
  /** An id unique on the page; the heading takes it. */
  id: string;
  title: ReactNode;
  /** One line under the heading that says what the section is for. */
  note?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border pb-2">
        <div className="min-w-0 flex-1">
          <h2 id={id} className={SECTION_HEADING}>
            {title}
          </h2>
          {note ? <p className={FINE_PRINT}>{note}</p> : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      <div className="pt-3">{children}</div>
    </section>
  );
}

/**
 * Facts about one thing, as rows of a label and its value with a hairline
 * between them. `columns` sets them two abreast on a wide screen.
 */
export function Facts({
  label,
  columns = false,
  children,
}: {
  label?: string;
  columns?: boolean;
  children: ReactNode;
}) {
  return (
    <dl aria-label={label} className={columns ? 'grid gap-x-12 lg:grid-cols-2' : undefined}>
      {children}
    </dl>
  );
}

/** One fact: what it is, and its value. A long value wraps under its label. */
export function Fact({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-6 gap-y-0.5 border-b border-border/60 py-2.5 text-sm leading-5">
      <dt className="w-40 shrink-0 text-secondary">{label}</dt>
      <dd className="min-w-0 flex-1 basis-48 break-words text-foreground">{children}</dd>
    </div>
  );
}

/** A value there is none of ("None", "Never", "Not measured"), set quietly. */
export const EMPTY_VALUE = 'text-muted';
