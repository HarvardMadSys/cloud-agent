import type { InputHTMLAttributes, ReactNode } from 'react';

import { About } from '@/components/ui/About';
import { StatusLine } from '@/components/ui/ErrorText';
import { RESOURCE_FILL, type Resource } from '@/design/colors/charts';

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
export function Meter({
  share,
  of = 'turns',
  className = 'w-14',
}: {
  share: number;
  of?: Resource;
  className?: string;
}) {
  const percent = Math.max(0, Math.min(100, Math.round(share * 100)));
  return (
    <span
      aria-hidden="true"
      className={`inline-block h-1 overflow-hidden rounded-full bg-border align-middle ${className}`}
    >
      <span
        className={`block h-full rounded-full ${RESOURCE_FILL[of]}`}
        style={{ width: `${percent}%` }}
      />
    </span>
  );
}

// A detail page (one account, one sandbox, one turn) is drawn the same way: a
// `PageHeader` with the thing's name, its state and its actions; its `Facts` as
// rows; then a `Section` each, under a hairline.

/** States under a heading, each with what it is the state of. */
const HEAD_STATES = 'flex flex-wrap items-center gap-x-6 gap-y-1 text-sm leading-5';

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
/** The same at the end of a section's heading, 44px under a finger without a higher heading. */
export const SECTION_LINK = `text-sm ${DETAIL_LINK} [@media(pointer:coarse)]:-my-3 [@media(pointer:coarse)]:inline-flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11 [@media(pointer:coarse)]:items-center [@media(pointer:coarse)]:justify-end`;
/** The same on a line of a list: 44px high under a finger. */
export const LIST_LINK = `${DETAIL_LINK} [@media(pointer:coarse)]:inline-flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center`;
/** With it, a link or a name on a line of its own is 44px high under a finger, in the same room. */
export const LINK_REACH =
  'inline-block [@media(pointer:coarse)]:-my-3.5 [@media(pointer:coarse)]:py-3.5';
/** The same at the end of a heading, where a finger gets 44px of height over it. */
export const HEAD_LINK = `text-sm ${DETAIL_LINK} [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:top-1/2 [@media(pointer:coarse)]:after:h-11 [@media(pointer:coarse)]:after:-translate-y-1/2`;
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

/** A heading that stands without a `Section`, with an (i) after it where there is more to say. */
export function HeadingAbout({
  name,
  about,
  children,
}: {
  /** The heading's words, for the (i)'s own name. */
  name: string;
  about?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-w-0 items-center gap-1">
      {children}
      {about ? <About name={name}>{about}</About> : null}
    </div>
  );
}

/**
 * A tick box and its label, as a form row. What ticking it does goes behind an (i), outside the
 * label, so that a press on it does not tick the box.
 */
export function CheckRow({
  label,
  mark,
  about,
  className = '',
  ...input
}: {
  label: string;
  /** A word after the label that is not in the box's name, such as "Changed". */
  mark?: ReactNode;
  about?: ReactNode;
} & Omit<InputHTMLAttributes<HTMLInputElement>, 'about' | 'type'>) {
  return (
    <div
      className={`flex items-start gap-1 border-t border-border/60 py-3.5 text-sm leading-6 text-foreground first:border-t-0 ${className}`}
    >
      {/* On touch its target takes the row's own space above and below. */}
      <label className="flex min-w-0 items-start gap-3 [@media(pointer:coarse)]:-my-2.5 [@media(pointer:coarse)]:py-2.5">
        <input aria-label={label} {...input} type="checkbox" className="mt-1 h-4 w-4 shrink-0" />
        <span className="min-w-0 font-medium">
          {label}
          {mark}
        </span>
      </label>
      {about ? (
        <span className="mt-0.5 inline-flex shrink-0">
          <About name={label}>{about}</About>
        </span>
      ) : null}
    </div>
  );
}
