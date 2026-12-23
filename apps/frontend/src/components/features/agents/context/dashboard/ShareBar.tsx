'use client';

// A total over one stacked bar of its shares. The legend under the bar is the accessible list. A
// share too small to draw keeps a minimum width; a part worth nothing has no segment.

import type { ReactNode } from 'react';
import { PartsBar, barSpans, type BarPart } from './PartsBar';

/** The shortest segment drawn, in percent of the bar. */
const SHARE_LEAST = 1;

export function ShareBar({
  segments,
  total,
  sub,
  aside,
  tip,
  hoverKey,
  onHoverKey,
}: {
  segments: BarPart[];
  total: ReactNode;
  sub: ReactNode;
  /** Figures that go with the total, at the end of its line. */
  aside?: ReactNode;
  /** What the total counts, on hover. */
  tip?: string;
  hoverKey: string | null;
  onHoverKey: (key: string | null) => void;
}) {
  return (
    <div>
      <div className="flex min-h-9 flex-wrap items-baseline justify-between gap-x-5">
        <p className="flex items-baseline gap-2 text-foreground" title={tip}>
          <b
            className={`text-[1.75rem] font-semibold leading-9 tracking-[-0.03em] tabular-nums ${total === '—' ? 'text-muted' : ''}`}
          >
            {total}
          </b>
          <span className="text-[13px] text-secondary">{sub}</span>
        </p>
        {aside}
      </div>
      <PartsBar
        spans={barSpans(segments, 0, SHARE_LEAST)}
        className="mt-2 h-3"
        radius={4}
        dim={hoverKey}
        onPart={onHoverKey}
      />
    </div>
  );
}
