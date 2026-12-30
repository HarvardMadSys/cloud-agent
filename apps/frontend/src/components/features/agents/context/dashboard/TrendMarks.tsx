'use client';

import { formatTokens } from '@/lib/metricFormat';
import { COMPACTION, DURATION, HATCH_FILL } from '@/design/colors/context';
import { signedTokens } from '../contextPresent';
import {
  axisTicks,
  gapRuns,
  runSpans,
  spacedLabels,
  windowRuns,
  type TrendColumn,
} from './trendModel';

type Scale = (value: number) => number;

/** Room left of the plot for the axis labels, in pixels. */
export const AXIS_W = 44;

export function TokenAxis({
  up,
  down,
  delta,
  width,
  y,
}: {
  up: number;
  down: number;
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
            vectorEffect="non-scaling-stroke"
          />
        ))}
    </g>
  );
}

/** Pixels a run's label needs, with its word and as a number alone. */
const RUN_LABEL_PX = 46;
const RUN_NUMBER_PX = 20;
/** The first run's word alone. */
const RUN_WORD_PX = 36;

interface RunMark {
  turnNo: number;
  /** Where the run begins, or its one column where each column is a run. */
  place: number;
  label: 'words' | 'number' | null;
}

/** Where each run is named under the plot: in words where every one fits, else by number. */
export function runMarks(
  columns: TrendColumn[],
  x: Scale,
  width: number,
  perRun: boolean,
): RunMark[] {
  const spans = runSpans(columns);
  const places = spans.map(({ from }) =>
    // Between the run's first column and the one before it.
    perRun || from === 0 ? x(from) : (x(from - 1) + x(from)) / 2,
  );
  // A label by itself is a little narrower than the room it needs beside the next one.
  const end = width + 6;
  const fits = (px: number) =>
    spacedLabels(places, px).map(
      (spaced, i) => spaced && places[i] + (perRun ? px / 2 : px) <= end,
    );
  const words = fits(RUN_LABEL_PX);
  const all = words.every(Boolean);
  const numbers = fits(RUN_NUMBER_PX);
  return spans.map(({ turnNo }, i) => {
    let label: RunMark['label'] = null;
    if (all || (i === 0 && words[0])) label = 'words';
    // The first run's word takes the room of the numbers next to it.
    else if (numbers[i] && places[i] - places[0] >= RUN_WORD_PX) label = 'number';
    return { turnNo, place: places[i], label };
  });
}

/** A hairline where each run begins. */
export function RunLines({
  marks,
  top,
  bottom,
}: {
  marks: RunMark[];
  top: number;
  bottom: number;
}) {
  return (
    <g data-testid="trend-runs">
      {marks.slice(1).map(({ turnNo, place }) => (
        <line
          key={turnNo}
          x1={place}
          x2={place}
          y1={top}
          y2={bottom}
          className="stroke-border"
          vectorEffect="non-scaling-stroke"
        />
      ))}
    </g>
  );
}

export function RunLabels({
  marks,
  y,
  centred,
  name,
}: {
  marks: RunMark[];
  y: number;
  centred: boolean;
  name: (turn: number) => string;
}) {
  return (
    <g>
      {marks.map(({ turnNo, place, label }, i) =>
        label ? (
          <text
            key={turnNo}
            x={place + (centred || i === 0 ? 0 : 4)}
            y={y}
            textAnchor={centred && i > 0 ? 'middle' : 'start'}
            className="fill-muted text-[12px] tabular-nums"
          >
            {label === 'words' ? name(turnNo) : turnNo}
          </text>
        ) : null,
      )}
    </g>
  );
}

/** A compaction, before the first request that followed it. */
export function CompactionMark({ x, top, bottom }: { x: number; top: number; bottom: number }) {
  return (
    <g>
      <line
        x1={x}
        x2={x}
        y1={top}
        y2={bottom}
        className={COMPACTION.stroke}
        strokeDasharray="3 3"
      />
      <path d={`M${x - 4},0 L${x + 4},0 L${x},6 Z`} className={COMPACTION.fill} />
    </g>
  );
}

/** How long each request's step took, on a scale of its own under the plot. */
export function DurationLane({
  columns,
  longest,
  top,
  height,
  width,
  x,
  label,
}: {
  columns: TrendColumn[];
  longest: number;
  top: number;
  height: number;
  width: number;
  x: Scale;
  label: string;
}) {
  const pitch = columns.length > 1 ? x(1) - x(0) : width;
  const bar = Math.max(1, Math.min(10, pitch * 0.6));
  return (
    <g data-testid="trend-duration">
      <line x1={AXIS_W} x2={width} y1={top} y2={top} className="stroke-border" />
      <text
        x={AXIS_W - 6}
        y={top}
        textAnchor="end"
        dominantBaseline="middle"
        className="fill-muted text-[12px] tabular-nums"
      >
        {label}
      </text>
      <line x1={AXIS_W} x2={width} y1={top + height} y2={top + height} className="stroke-border" />
      {columns.map((column, i) => {
        if (column.stepMs === null) return null;
        const tall = Math.max(1, (column.stepMs / Math.max(1, longest)) * (height - 2));
        return (
          <rect
            key={column.index}
            x={x(i) - bar / 2}
            y={top + height - tall}
            width={bar}
            height={tall}
            rx={Math.min(1.5, bar / 2)}
            className={DURATION.fill}
          />
        );
      })}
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
          <rect width={2} height={5} className={HATCH_FILL} />
        </pattern>
      </defs>
      {gapRuns(columns, x, y).map((points) => (
        <polygon key={points} points={points} fill={`url(#${id})`} />
      ))}
    </g>
  );
}
