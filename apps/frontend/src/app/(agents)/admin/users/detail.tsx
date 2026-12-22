import Link from 'next/link';
import type { ReactNode } from 'react';
import { HEAD_ACTIONS, PAGE_HEAD } from '../console';

// What the pages under Admin → Users that show one thing (an account, a team,
// the sign-up rules, mail) are headed and laid out with, beside the shared
// pieces in `../console`: the way back over the heading, the heading with its
// state under it, and form rows with a hairline between them.

/** The heading of a detail page, as `AdminPageHeader` sets a list's. */
const DETAIL_TITLE =
  'flex flex-wrap items-baseline gap-x-2.5 gap-y-1 text-[1.375rem] font-semibold leading-7 tracking-[-0.02em] text-foreground';

/** One line under a detail page's heading that says what the page is for. */
export const HEAD_NOTE = 'mt-1 max-w-3xl text-sm leading-5 text-secondary';

/** An id under a heading: set quietly, in the face ids are copied from. */
export const HEAD_ID = 'mt-1 break-all font-mono text-xs leading-5 text-muted';

/** A word beside a name that says what the account is, such as Admin. */
export const NAME_MARK = 'shrink-0 text-xs font-normal tracking-normal text-secondary';

/** The quiet way back to the list, over the heading. */
export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <p>
      <Link
        href={href}
        className="ui-focus-ring -my-1 inline-flex min-h-8 items-center gap-1 rounded text-sm text-secondary transition-colors hover:text-foreground"
      >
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
        {children}
      </Link>
    </p>
  );
}

/**
 * A detail page's head: the way back, then one row with the `h1` that names
 * the thing, what is said under it (its id, its state, a line about the page)
 * and the page's actions at the far end.
 */
export function DetailHead({
  back,
  title,
  mark,
  children,
  actions,
}: {
  back: ReactNode;
  title: ReactNode;
  /** A word beside the name, inside the heading. */
  mark?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-2">
      {back}
      <div className={PAGE_HEAD}>
        <div className="min-w-0 flex-1 basis-80">
          <h1 className={DETAIL_TITLE}>
            <span className="min-w-0 break-words">{title}</span>
            {mark}
          </h1>
          {children}
        </div>
        {actions ? <div className={HEAD_ACTIONS}>{actions}</div> : null}
      </div>
    </header>
  );
}

/** States under a heading, each with what it is the state of. */
export const HEAD_STATES = 'mt-2 flex flex-wrap gap-x-6 gap-y-1 text-sm leading-5';
export const HEAD_STATE = 'flex min-w-0 items-center gap-2';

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

/** What the page says after something was done, as text with a rule over and under it. */
export const RESULT_NOTE = 'border-y border-border py-3 text-sm leading-6 text-secondary';

/**
 * Around a `TypedConfirmation`: takes its frame and tint away, so the
 * confirmation reads as part of the section it is in. Its red warning line and
 * red button still say what it does.
 */
export const FLAT_CONFIRMATION =
  '[&>form]:rounded-none [&>form]:border-0 [&>form]:bg-transparent [&>form]:p-0';

/**
 * What a form or a list says about a read or a change, as text on the page:
 * an error in the error ink and announced at once, anything else quietly.
 */
export function Notice({ error, children }: { error?: boolean; children: ReactNode }) {
  return (
    <p
      role={error ? 'alert' : 'status'}
      className={`break-words text-sm leading-6 ${error ? 'text-status-error' : 'text-secondary'}`}
    >
      {children}
    </p>
  );
}
