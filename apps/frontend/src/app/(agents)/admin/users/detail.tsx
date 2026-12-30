// What the pages under Admin → Users that show one thing (an account, the
// sign-up rules) keep to themselves. The head, the form rows and the text
// notice they share with the other detail pages are in `../console`.

/** What the page says after something was done, as text with a rule over and under it. */
export const RESULT_NOTE = 'border-y border-border py-3 text-sm leading-6 text-secondary';

/** A row of an account's history: what happened, and when at the far end. */
export const HISTORY_ROW =
  'flex flex-wrap items-baseline justify-between gap-x-6 border-b border-border/60 py-2.5 text-sm leading-5 text-foreground';

/**
 * Around a `TypedConfirmation`: takes its frame and tint away, so the
 * confirmation reads as part of the section it is in. Its red warning line and
 * red button still say what it does.
 */
export const FLAT_CONFIRMATION =
  '[&>form]:rounded-none [&>form]:border-0 [&>form]:bg-transparent [&>form]:p-0';
