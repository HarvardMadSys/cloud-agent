'use client';

// One stacked bar of shares, for every card. A segment has the whole bar's box and is clipped to
// its own stretch of it. A change of the numbers then slides every joint to its new place on one
// spring, and nothing is stretched or laid out again.

import { HATCH } from '@/design/colors/context';

export interface BarPart {
  key: string;
  /** A Tailwind background class. */
  bg: string;
  value: number;
  /** Drawn hatched: a part of the whole that no record itemizes. */
  hatched?: boolean;
}

export interface BarSpan extends BarPart {
  /** Where it starts and how long it is, in percent of the bar. */
  start: number;
  pct: number;
}

/**
 * Where each part lies in a bar that stands for `whole`. A part too small to see is drawn `minPct`
 * long, which the longer parts give up. A part worth nothing keeps its place, with no length, so
 * that it can grow from there.
 */
export function barSpans(parts: readonly BarPart[], whole: number, minPct = 0): BarSpan[] {
  const sized = parts.map((part) => ({
    ...part,
    value: Number.isFinite(part.value) ? Math.max(0, part.value) : 0,
  }));
  const sum = sized.reduce((total, part) => total + part.value, 0);
  const full = Math.max(whole, sum);
  if (full <= 0) return [];
  const raw = sized.map((part) => (part.value / full) * 100);
  const small = raw.map((pct) => pct > 0 && pct < minPct);
  const lent = raw.reduce((total, pct, i) => (small[i] ? total + minPct - pct : total), 0);
  const long = raw.reduce((total, pct, i) => (small[i] ? total : total + pct), 0);
  const keep = long > lent ? (long - lent) / long : 1;
  let start = 0;
  return sized.map((part, i) => {
    const pct = small[i] ? minPct : raw[i] * keep;
    const span = { ...part, start, pct };
    start += pct;
    return span;
  });
}

const SEGMENT =
  'absolute inset-0 [transition:clip-path_var(--ui-duration-smooth)_var(--ui-spring-smooth),opacity_var(--ui-duration-fast)_var(--ui-ease)]';
/** The page's colour shows between two segments, in pixels. */
const GAP = 2;

/** The bar's stretch from `start` to `end`, in percent of its length. */
function stretch(start: number, end: number): string {
  const from = start > 0 ? `calc(${start}% + ${GAP}px)` : '0%';
  return `inset(0 ${Math.max(0, 100 - end)}% 0 ${from})`;
}

export function PartsBar({
  spans,
  className,
  radius,
  dim,
  onPart,
  onPick,
}: {
  spans: readonly BarSpan[];
  className: string;
  /** Of its corners, in pixels. */
  radius: number;
  /** Fades every segment but this one's. */
  dim?: string | null;
  onPart?: (key: string | null) => void;
  /** A segment pressed. Its row does the same for the keyboard. */
  onPick?: (key: string) => void;
}) {
  const end = spans.reduce((most, span) => Math.max(most, span.start + span.pct), 0);
  const dimming = Boolean(dim) && spans.some((span) => span.key === dim && span.pct > 0);
  return (
    <div
      aria-hidden="true"
      className={`relative isolate overflow-hidden bg-surface ${className}`}
      style={{ borderRadius: radius }}
      onPointerLeave={onPart && (() => onPart(null))}
    >
      {spans.map((span) => (
        <span
          key={span.key}
          data-part={span.key}
          onPointerEnter={onPart && (() => onPart(span.key))}
          onClick={onPick && (() => onPick(span.key))}
          className={`${SEGMENT} ${span.hatched ? `bg-surface-hover ${HATCH}` : span.bg} ${onPick && !span.hatched ? 'cursor-pointer' : ''} ${dimming && dim !== span.key ? 'opacity-25' : ''}`}
          style={{ clipPath: stretch(span.start, span.start + span.pct) }}
        />
      ))}
      {/* What is left of the whole. */}
      <span
        className={`${SEGMENT} bg-surface-hover`}
        style={{ clipPath: stretch(Math.min(100, end), 100) }}
      />
    </div>
  );
}
