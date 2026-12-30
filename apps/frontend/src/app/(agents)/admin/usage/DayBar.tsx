import { dayBar, DAY_WHOLE, type DayMeasure } from '@/design/colors/charts';

const MOTION = 'transition-[height,background-color] duration-smooth ease-ui';

/**
 * A day's bar. Where the page is held to one user or model, `share` is their part of it: the part
 * stands in the day's colour, and the rest is a pale ground of it.
 */
export function DayBar({
  share,
  measure,
  shown,
  partial,
  height,
  className,
}: {
  /** Undefined where the page shows all turns; null where the part is not known. */
  share: number | null | undefined;
  measure: DayMeasure;
  shown: boolean;
  partial: boolean;
  height: number;
  className: string;
}) {
  if (share === undefined)
    return (
      <span
        data-shown={shown || undefined}
        className={`block rounded-t transition-colors ${className} ${dayBar(shown, partial, height, measure)}`}
        style={{ height: `${height}%` }}
      />
    );
  const { ground, ...edges } = DAY_WHOLE[measure];
  const edge = shown ? edges.shown : edges.rest;
  return (
    <span
      data-shown={shown || undefined}
      className={`flex items-end overflow-hidden rounded-t ${className} ${
        height > 0 ? `${partial ? 'border-2 border-b-0' : 'border-t-2'} ${ground} ${edge}` : ''
      }`}
      style={{ height: `${height}%` }}
    >
      {share ? (
        <span
          data-part
          className={`block min-h-0.5 w-full ${MOTION} ${dayBar(shown, false, height, measure)}`}
          style={{ height: `${share * 100}%` }}
        />
      ) : null}
    </span>
  );
}
