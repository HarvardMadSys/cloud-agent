'use client';

// What the Context trend draws around its areas and line: the token axis, the
// reported context window as a dashed line, and the part of each reported input
// that the areas do not itemize, hatched up to the reported line.

import { formatTokens } from '@/lib/metricFormat';
import { signedTokens } from '../contextPresent';
import { axisTicks, gapRuns, windowRuns, type TrendColumn } from './trendModel';

type Scale = (value: number) => number;

/** Room left of the plot for the axis labels, in pixels. */
export const AXIS_W = 44;

/** Token amounts at round steps, each with a faint line across the plot. */
export function TokenAxis({
  up,
  down,
  delta,
  width,
  y,
}: {
  up: number;
  down: number;
  /** The plot shows changes: the labels carry a sign. */
  delta: boolean;
  width: number;
  y: Scale;
}) {
  return (
    <g data-testid="trend-axis">
      {axisTicks(up, down).map((value) => (
        <g key={value}>
          <line x1={AXIS_W} x2={width} y1={y(value)} y2={y(value)} className="stroke-border" />
          <text
            x={AXIS_W - 6}
            y={y(value)}
            textAnchor="end"
            dominantBaseline="middle"
            className="fill-muted text-[12px] tabular-nums"
          >
            {delta ? signedTokens(value, formatTokens) : formatTokens(value)}
          </text>
        </g>
      ))}
    </g>
  );
}

/** The context window, dashed, over the requests that reported one that fits the scale. */
export function WindowLine({
  columns,
  top,
  width,
  x,
  y,
}: {
  columns: TrendColumn[];
  /** The scale's top: a larger window is above the plot. */
  top: number;
  width: number;
  x: Scale;
  y: Scale;
}) {
  const half = columns.length > 1 ? (x(1) - x(0)) / 2 : width;
  return (
    <g data-testid="trend-window">
      {windowRuns(columns)
        .filter((run) => run.window <= top)
        .map((run) => (
          <line
            key={run.from}
            x1={Math.max(AXIS_W, x(run.from) - half)}
            x2={Math.min(width, x(run.to) + half)}
            y1={y(run.window)}
            y2={y(run.window)}
            className="stroke-muted"
            strokeDasharray="6 4"
            strokeWidth={1.25}
          />
        ))}
    </g>
  );
}

/** The input reported above the areas, hatched as the window card's bar is. */
export function UnitemizedGap({
  id,
  columns,
  x,
  y,
}: {
  /** The pattern's id, one per chart on the page. */
  id: string;
  columns: TrendColumn[];
  x: Scale;
  y: Scale;
}) {
  return (
    <g data-testid="trend-gap">
      <defs>
        <pattern
          id={id}
          width={5}
          height={5}
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width={2} height={5} fill="rgb(148 163 184 / 0.6)" />
        </pattern>
      </defs>
      {gapRuns(columns, x, y).map((points) => (
        <polygon key={points} points={points} fill={`url(#${id})`} />
      ))}
    </g>
  );
}
