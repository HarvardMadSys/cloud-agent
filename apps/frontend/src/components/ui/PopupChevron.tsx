/** The chevron of a control that opens a menu or a list over the page: down, and up while open. */
export function PopupChevron({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      data-popup-chevron=""
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      className={`h-3.5 w-3.5 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-180' : ''}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m4 6 4 4 4-4" />
    </svg>
  );
}
