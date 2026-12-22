/** The 10px chevron of the new task's toolbar controls; it turns while its menu is open. */
export function ToolbarChevron({ open = false }: { open?: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 10 10"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`h-2.5 w-2.5 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy ${open ? 'rotate-180' : ''}`}
    >
      <path d="m2.5 3.75 2.5 2.5 2.5-2.5" />
    </svg>
  );
}
