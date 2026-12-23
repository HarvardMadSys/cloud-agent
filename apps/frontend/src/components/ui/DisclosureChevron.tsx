/**
 * The chevron of everything that opens in place: right while closed, down while open. In a
 * `<summary>` its `<details>` turns it; elsewhere `open` does. The last line of a list, which opens
 * the rest of it, is `atEnd`: down while closed, up while open. What opens over the page has a
 * `PopupChevron`.
 */
export function DisclosureChevron({
  open = false,
  atEnd = false,
  className = '',
}: {
  open?: boolean;
  atEnd?: boolean;
  className?: string;
}) {
  const closedTurn = atEnd ? 'rotate-90' : '';
  const openTurn = atEnd ? '-rotate-90' : 'rotate-90';
  return (
    <svg
      aria-hidden="true"
      data-disclosure-chevron=""
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      className={`h-3.5 w-3.5 shrink-0 transition-transform duration-snappy ease-spring-snappy [details[open]>summary_&]:rotate-90 ${open ? openTurn : closedTurn} ${className}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m6 4 4 4-4 4" />
    </svg>
  );
}

/** Classes for a `<summary>` that hide the browser's triangle. */
export const DISCLOSURE_SUMMARY =
  'flex cursor-pointer list-none items-center gap-1.5 [&::-webkit-details-marker]:hidden';
