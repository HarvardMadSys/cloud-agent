export function MultiRepoProjectMark({ className = 'h-4 w-4 shrink-0' }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.3}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M2 4.25A1.25 1.25 0 0 1 3.25 3h2.9l1.3 1.5h5.3A1.25 1.25 0 0 1 14 5.75v6A1.25 1.25 0 0 1 12.75 13h-9.5A1.25 1.25 0 0 1 2 11.75v-7.5Z" />
      <path d="M4.5 7.75h7M4.5 10.25h4.5" />
    </svg>
  );
}
