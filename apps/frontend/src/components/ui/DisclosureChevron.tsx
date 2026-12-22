/** A `<summary>`'s chevron: right while its `<details>` is closed, down while open. */
export function DisclosureChevron({ className = '' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      data-disclosure-chevron=""
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      className={`h-3.5 w-3.5 shrink-0 transition-transform duration-snappy ease-spring-snappy [details[open]>summary_&]:rotate-90 ${className}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m6 4 4 4-4 4" />
    </svg>
  );
}

/** Classes for a `<summary>` that hide the browser's triangle. */
export const DISCLOSURE_SUMMARY =
  'flex cursor-pointer list-none items-center gap-1.5 [&::-webkit-details-marker]:hidden';
