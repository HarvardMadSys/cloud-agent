/**
 * The chevron a disclosure turns, in place of the browser's own triangle: it
 * points right while closed and down while open, turning on the snappy spring
 * (`--ui-duration-snappy`, 260ms), as a control answering a press does.
 * Inside a `<summary>` it follows its `<details>`; elsewhere `open` says which
 * way it points. Where the reader asked for reduced motion it turns at once
 * (`globals.css`).
 */
export function DisclosureChevron({
  open,
  className = '',
}: {
  /** Which way it points outside a `<summary>`; inside one, its `<details>` says. */
  open?: boolean;
  className?: string;
}) {
  const turn = open === undefined ? '[details[open]>summary_&]:rotate-90' : open ? 'rotate-90' : '';
  return (
    <svg
      aria-hidden="true"
      data-disclosure-chevron=""
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      className={`h-3.5 w-3.5 shrink-0 transition-transform duration-snappy ease-spring-snappy ${turn} ${className}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m6 4 4 4-4 4" />
    </svg>
  );
}

/** A `<summary>`'s classes that hide the browser's triangle, for a `DisclosureChevron` in it. */
export const DISCLOSURE_SUMMARY =
  'flex cursor-pointer list-none items-center gap-1.5 [&::-webkit-details-marker]:hidden';
