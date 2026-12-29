import { dayBarClass } from './dashboard';

const MOTION = 'transition-[height,background-color] duration-smooth ease-ui';

/**
 * A day's bar. Where the page is held to one user or model, `share` is their part of it: the part
 * stands in the day's ink, and the rest is as light as a line.
 */
export function DayBar({
  share,
  shown,
  partial,
  height,
  className,
}: {
  /** Undefined where the page shows all turns; null where the part is not known. */
  share: number | null | undefined;
  shown: boolean;
  partial: boolean;
  height: number;
  className: string;
}) {
  if (share === undefined)
    return (
      <span
        data-shown={shown || undefined}
        className={`block rounded-t transition-colors ${className} ${dayBarClass(shown, partial, height)}`}
        style={{ height: `${height}%` }}
      />
    );
  const edge = shown ? 'border-foreground' : 'border-border-strong group-hover:border-foreground';
  return (
    <span
      data-shown={shown || undefined}
      className={`flex items-end overflow-hidden rounded-t ${className} ${
        height > 0
          ? `${partial ? 'border-2 border-b-0 bg-border/50' : 'border-t-2 bg-border'} ${edge}`
          : ''
      }`}
      style={{ height: `${height}%` }}
    >
      {share ? (
        <span
          data-part
          className={`block min-h-0.5 w-full ${MOTION} ${shown ? 'bg-foreground' : 'bg-muted group-hover:bg-foreground'}`}
          style={{ height: `${share * 100}%` }}
        />
      ) : null}
    </span>
  );
}
