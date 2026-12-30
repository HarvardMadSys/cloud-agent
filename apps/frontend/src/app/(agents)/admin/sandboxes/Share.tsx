import { HIGH_FILL, RESOURCE_FILL, type Resource } from '@/design/colors/charts';

/** From here on a share of a limit is shown as high. */
const HIGH = 0.8;

/** A share as a percentage, whole. */
export const percentOf = (share: number) => Math.max(0, Math.round(share * 100));

/** The bar of a share. It is decoration for the figure beside it. */
export function ShareBar({
  share,
  of,
  className,
}: {
  share: number | null;
  of: Resource;
  className: string;
}) {
  return (
    <span
      aria-hidden="true"
      className={`h-1 shrink-0 overflow-hidden rounded-full bg-border ${className}`}
    >
      <span
        className={`block h-full rounded-full ${share !== null && share >= HIGH ? HIGH_FILL : RESOURCE_FILL[of]}`}
        style={{ width: `${Math.min(100, percentOf(share ?? 0))}%` }}
      />
    </span>
  );
}

/** A share of a limit in a table: its bar, then the percentage. */
export function Share({ share, of }: { share: number; of: Resource }) {
  return (
    <span className="flex items-center gap-2 tabular-nums">
      <ShareBar share={share} of={of} className="block w-14 list-narrow:hidden" />
      {percentOf(share)}%
    </span>
  );
}
