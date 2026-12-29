/** From here on a share of a limit is shown as high. */
const HIGH = 0.8;

/** A share as a percentage, whole. */
export const percentOf = (share: number) => Math.max(0, Math.round(share * 100));

/** The bar of a share. It is decoration for the figure beside it. */
export function ShareBar({ share, className }: { share: number | null; className: string }) {
  return (
    <span
      aria-hidden="true"
      className={`h-1 shrink-0 overflow-hidden rounded-full bg-border ${className}`}
    >
      <span
        className={`block h-full rounded-full ${share !== null && share >= HIGH ? 'bg-status-warning' : 'bg-muted'}`}
        style={{ width: `${Math.min(100, percentOf(share ?? 0))}%` }}
      />
    </span>
  );
}

/** A share of a limit in a table: its bar, then the percentage. */
export function Share({ share }: { share: number }) {
  return (
    <span className="flex items-center gap-2 tabular-nums">
      <ShareBar share={share} className="block w-14" />
      {percentOf(share)}%
    </span>
  );
}
