'use client';

// A measured reading of a host, with its bar.

import type { CapacityCell } from './capacity';
import { RESOURCE_FILL, type Resource } from '@/design/colors/charts';

/**
 * A 0-100 reading as a bar beside its number.
 *
 * The chart's own axis, at the size of a line of text. "8%" and "82%" are the
 * same shape of text; the bar is what makes the difference visible without
 * reading. It is drawn only for a value that was
 * measured — the same rule the number follows — and `aria-hidden`, because the
 * number beside it is the accessible reading and an unlabelled bar is not.
 */
function Meter({ value, of, muted }: { value: number; of: Resource; muted: boolean }) {
  const width = Math.min(100, Math.max(0, value));
  return (
    <span aria-hidden className="block h-1 w-16 shrink-0 overflow-hidden rounded-full bg-border">
      <span
        className={`block h-full rounded-full ${muted ? 'bg-border-strong' : RESOURCE_FILL[of]}`}
        style={{ width: `${width}%` }}
      />
    </span>
  );
}

export function CapabilityCell({
  cell,
  muted = false,
  meter = null,
  of = 'turns',
  className = '',
}: {
  cell: CapacityCell;
  className?: string;
  muted?: boolean;
  /** The cell's own 0-100 reading, or null when nothing was measured. */
  meter?: number | null;
  of?: Resource;
}) {
  return (
    <div
      // A stale observation keeps its number and loses its confidence; the
      // muted value reinforces the explicit warning over the curves.
      className={`${muted ? 'text-muted' : 'text-foreground'} ${className}`}
      title={cell.title ?? undefined}
    >
      <span className="flex flex-wrap items-center gap-x-3">
        <span className="tabular-nums">{cell.text}</span>
        {meter !== null && <Meter value={meter} of={of} muted={muted} />}
      </span>
      {cell.note !== null && (
        <span className="mt-0.5 block text-xs text-secondary">{cell.note}</span>
      )}
    </div>
  );
}
