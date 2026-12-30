/**
 * The app's mark: a terminal prompt on a rounded tile, in the accent colour.
 *
 * The same drawing as `app/icon.svg`, the tab's icon. The tile's corners and
 * the weight of its lines are those of FreeInference's icon.
 */
export function BrandMark({ className = 'h-[22px] w-[22px]' }: { className?: string }) {
  return (
    <svg aria-hidden="true" className={`shrink-0 ${className}`} viewBox="0 0 48 48">
      <rect className="fill-accent" width={48} height={48} rx={11.25} />
      <path
        className="stroke-accent-foreground"
        fill="none"
        strokeWidth={3.375}
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M13 15l9.5 8.75L13 32.5M25.5 33H35"
      />
    </svg>
  );
}
