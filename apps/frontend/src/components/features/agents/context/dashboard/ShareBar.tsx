'use client';

// A total over one stacked bar of its shares. The segments are hidden from
// assistive technology; the legend under the bar is the accessible list. A
// share too small to draw keeps a minimum width, so that a part that exists is
// never invisible, and a part worth nothing has no segment at all.

import type { ReactNode } from 'react';

export interface ShareSegment {
  key: string;
  /** A Tailwind background class. */
  bg: string;
  value: number;
}

/** The segments worth drawing, each with its share of their sum in percent. */
export function shareSpans(segments: ShareSegment[]): { key: string; bg: string; pct: number }[] {
  const drawn = segments.filter((s) => Number.isFinite(s.value) && s.value > 0);
  const total = drawn.reduce((sum, s) => sum + s.value, 0);
  if (total <= 0) return [];
  return drawn.map((s) => ({ key: s.key, bg: s.bg, pct: (s.value / total) * 100 }));
}

export function ShareBar({
  segments,
  total,
  sub,
  tip,
  hoverKey,
  onHoverKey,
}: {
  segments: ShareSegment[];
  total: ReactNode;
  sub?: ReactNode;
  /** What the total counts, on hover. */
  tip?: string;
  hoverKey?: string | null;
  onHoverKey?: (key: string | null) => void;
}) {
  const spans = shareSpans(segments);
  const hovering = hoverKey != null && spans.some((span) => span.key === hoverKey);
  return (
    <div>
      <p className="flex items-baseline gap-2 text-foreground" title={tip}>
        <b className="text-[1.75rem] font-semibold leading-8 tracking-[-0.025em] tabular-nums">
          {total}
        </b>
        {sub !== undefined ? <span className="text-[13px] text-muted">{sub}</span> : null}
      </p>
      <div
        aria-hidden="true"
        className="mt-3 flex h-2.5 gap-0.5 overflow-hidden rounded bg-surface-hover"
        onMouseLeave={() => onHoverKey?.(null)}
      >
        {spans.map((span) => (
          <span
            key={span.key}
            className={`h-full min-w-[3px] transition-opacity duration-[var(--ui-duration-fast)] ${span.bg} ${
              hovering && hoverKey !== span.key ? 'opacity-30' : ''
            }`}
            style={{ flex: `${span.pct} 1 0` }}
            onMouseEnter={() => onHoverKey?.(span.key)}
          />
        ))}
      </div>
    </div>
  );
}
