/**
 * The app's mark: a terminal prompt inside a shield, on the accent colour.
 *
 * The same drawing as `app/icon.svg`, the tab's icon. The view box is cropped
 * to the shield, so the mark is as tall as the box it is given.
 */
export function BrandMark({ className = 'h-[22px] w-[22px]' }: { className?: string }) {
  return (
    <svg aria-hidden="true" className={`shrink-0 ${className}`} viewBox="3 1.5 26 28.5">
      <path
        className="fill-accent"
        d="M6 2h20a2 2 0 0 1 2 2v12.5c0 7-4.6 11-12 13.5C8.6 27.5 4 23.5 4 16.5V4a2 2 0 0 1 2-2z"
      />
      <path
        className="stroke-accent-foreground"
        fill="none"
        strokeWidth={2.8}
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M10 9l5.5 5-5.5 5M17 19.5h5.5"
      />
    </svg>
  );
}
