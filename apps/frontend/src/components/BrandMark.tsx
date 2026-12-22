/** The app's mark: a terminal prompt on the accent colour. */
export function BrandMark({ className = 'h-[22px] w-[22px]' }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={`ui-brand-tile flex shrink-0 items-center justify-center rounded-[6px] ${className}`}
    >
      <svg
        className="h-3 w-3"
        fill="none"
        viewBox="0 0 12 12"
        stroke="currentColor"
        strokeWidth={1.5}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="M2 3.5 4.5 6 2 8.5M6.5 8.5H10" />
      </svg>
    </span>
  );
}
