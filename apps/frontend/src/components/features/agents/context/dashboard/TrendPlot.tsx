'use client';

// The trend's drawing: stacked areas or item bands, the reported line over them, the window, the
// runs under it and, on request, a lane of step times on a scale of its own.

import { memo, useCallback, useId, useRef, type PointerEvent } from 'react';
import { useLocale } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import { DnaColumns } from './DnaColumns';
import { partOf, swatchOf } from './palette';
import type { Overlay } from './TrendControls';
import {
  AXIS_W,
  CompactionMark,
  DurationLane,
  RunLabels,
  RunLines,
  TokenAxis,
  UnitemizedGap,
  WindowLine,
  runMarks,
} from './TrendMarks';
import { useTrendCamera } from './trendCamera';
import {
  lineRuns,
  stackedRuns,
  type DnaItems,
  type Granularity,
  type Maxima,
  type TrendColumn,
} from './trendModel';

const H = 208;
const PAD_TOP = 10;
/** Keeps the last request's dot and its halo inside the plot. */
const PAD_RIGHT = 8;
/** Under the plot: the runs' names, and the lane of step times when it is on. */
const RUNS_H = 22;
const LANE_GAP = 14;
const LANE_H = 34;
/** Room beside the first column for half of its item band, in pixels. */
const EDGE = 7;
/** Closer together than this, in pixels, dots run together into a second line. */
const DOTS_APART = 14;

/** Where column `i` of `n` is drawn. */
export function columnX(i: number, n: number, width: number): number {
  const plot = Math.max(1, width - AXIS_W - PAD_RIGHT);
  return AXIS_W + (n > 1 ? (i * plot) / (n - 1) : plot / 2);
}

/** Where zero is drawn, and the pixels of one token. In Delta there is room under zero too. */
function plotScale({ total, up, down }: Maxima, delta: boolean): { zero: number; unit: number } {
  const span = Math.max(1, delta ? up + down : total);
  const unit = (H - PAD_TOP) / span;
  return { zero: delta ? PAD_TOP + up * unit : H, unit };
}

export function TrendPlot({
  visible,
  keys,
  width,
  scale,
  delta,
  granularity,
  overlay,
  dna,
  selected,
  hover,
  onHover,
  onPick,
}: {
  visible: TrendColumn[];
  keys: string[];
  width: number;
  scale: Maxima;
  delta: boolean;
  granularity: Granularity;
  overlay: Overlay;
  dna: ReadonlyMap<number, DnaItems> | null;
  /** The selected and the hovered column, by their place among the visible ones. */
  selected: number | null;
  hover: number | null;
  onHover: (i: number | null) => void;
  onPick: (i: number) => void;
}) {
  const { t } = useLocale();
  const n = visible.length;
  const { zero, unit } = plotScale(scale, delta);
  const y = useCallback((value: number) => zero - value * unit, [zero, unit]);
  const x = useCallback((i: number) => columnX(i, n, width), [n, width]);
  const pitch = n > 1 ? x(1) - x(0) : width;
  const id = useId().replace(/:/g, '');
  const lane = overlay === 'duration';
  const bottom = lane ? H + LANE_GAP + LANE_H : H;
  const plot = useRef<SVGGElement>(null);
  const perRun = granularity === 'turn';
  useTrendCamera(
    plot,
    {
      kind: [granularity, delta, dna !== null].join(':'),
      first: visible[0].index,
      last: visible[n - 1].index,
      left: x(0),
      right: x(n - 1),
      zero,
      unit,
    },
    width,
  );
  const marks = runMarks(visible, x, width, perRun);
  const starts = perRun ? [] : marks;
  const pick = (event: { clientX: number; currentTarget: Element }) => {
    const { left } = event.currentTarget.getBoundingClientRect();
    const i = Math.round((event.clientX - left - x(0)) / Math.max(1, pitch));
    return Math.max(0, Math.min(n - 1, i));
  };
  const body = dna ? (
    <DnaColumns
      visible={visible}
      bands={dna}
      delta={delta}
      x={x}
      y={y}
      width={Math.max(2, Math.min(14, pitch * 0.8))}
    />
  ) : (
    <Areas columns={visible} keys={keys} x={x} y={y} gap={delta ? null : `gap-${id}`} />
  );
  return (
    <svg
      width={width}
      height={bottom + RUNS_H}
      className="block touch-pan-y cursor-crosshair overflow-visible"
      aria-hidden="true"
      data-scrub=""
      onPointerMove={(event: PointerEvent<SVGSVGElement>) => onHover(pick(event))}
      onPointerLeave={() => onHover(null)}
      onClick={(event) => onPick(pick(event))}
    >
      <defs>
        <clipPath id={`plot-${id}`}>
          <rect x={AXIS_W - EDGE} y={-1} width={width - AXIS_W + EDGE} height={H + 2} />
        </clipPath>
      </defs>
      <TokenAxis
        up={delta ? scale.up : scale.total}
        down={delta ? scale.down : 0}
        delta={delta}
        width={width}
        y={y}
      />
      <g clipPath={`url(#plot-${id})`}>
        <g ref={plot}>
          {body}
          <RunLines marks={starts} top={PAD_TOP} bottom={H} />
          {delta ? null : (
            <WindowLine columns={visible} top={scale.total} width={width} x={x} y={y} />
          )}
          <ReportedLine columns={visible} x={x} y={y} pitch={pitch} />
          {visible.map((column, i) =>
            column.afterCompaction ? (
              <CompactionMark key={column.index} x={x(i)} top={PAD_TOP} bottom={H} />
            ) : null,
          )}
        </g>
      </g>
      {lane ? (
        <>
          <RunLines marks={starts} top={H} bottom={bottom} />
          <DurationLane
            columns={visible}
            longest={scale.durationMs}
            top={H + LANE_GAP}
            height={LANE_H}
            width={width}
            x={x}
            label={formatDuration(scale.durationMs) ?? '—'}
          />
        </>
      ) : null}
      <RunLabels
        marks={marks}
        y={bottom + 16}
        centred={perRun}
        name={(turn) => t('context.peakDetail', { turn })}
      />
      {hover === null ? null : <HoverLine x={x(hover)} bottom={bottom} />}
      {selected === null ? null : (
        <Pointer
          x={x(selected)}
          // The drop at a compaction can end below a Delta plot; its dot stays on the edge.
          y={
            visible[selected].observed === null ? null : Math.min(H, y(visible[selected].observed))
          }
          bottom={bottom}
        />
      )}
    </svg>
  );
}

/** The recorded categories, stacked; `gap` names the hatch over them, which Delta has none of. */
function AreasView({
  columns,
  keys,
  x,
  y,
  gap,
}: {
  columns: TrendColumn[];
  keys: string[];
  x: (i: number) => number;
  y: (value: number) => number;
  gap: string | null;
}) {
  return (
    <>
      {stackedRuns(columns, keys, x, y).map((area) =>
        area.polygons.map((polygon, i) => (
          <polygon
            key={`${area.key}-${i}`}
            points={polygon}
            data-part={partOf(area.key)}
            // The page's own colour between two areas, as between a bar's segments.
            className={`stroke-surface ${swatchOf(area.key).fill}`}
            strokeWidth={0.75}
            vectorEffect="non-scaling-stroke"
          />
        )),
      )}
      {gap ? <UnitemizedGap id={gap} columns={columns} x={x} y={y} /> : null}
    </>
  );
}

const Areas = memo(AreasView);

/** The input the provider reported, over the areas; a request on its own is a dot. */
function ReportedLineView({
  columns,
  x,
  y,
  pitch,
}: {
  columns: TrendColumn[];
  x: (i: number) => number;
  y: (value: number) => number;
  pitch: number;
}) {
  const runs = lineRuns(
    columns.map((column) => column.observed),
    x,
    y,
  );
  const stroke = { strokeLinejoin: 'round', vectorEffect: 'non-scaling-stroke' } as const;
  const alone = (i: number) =>
    (columns[i - 1]?.observed ?? null) === null && (columns[i + 1]?.observed ?? null) === null;
  return (
    <>
      {/* Its own edge in the page's colour, so that the line reads over every area. */}
      {runs.map((run, i) => (
        <polyline
          key={`edge${i}`}
          points={run}
          className="fill-none stroke-surface"
          strokeWidth={4}
          {...stroke}
        />
      ))}
      {runs.map((run, i) => (
        <polyline
          key={i}
          points={run}
          className="fill-none stroke-foreground"
          strokeWidth={1.75}
          {...stroke}
        />
      ))}
      {columns.map(({ index, observed }, i) =>
        observed !== null && (pitch >= DOTS_APART || alone(i)) ? (
          <circle key={index} cx={x(i)} cy={y(observed)} r={2.25} className="fill-foreground" />
        ) : null,
      )}
    </>
  );
}

const ReportedLine = memo(ReportedLineView);

/** The column under the pointer. */
function HoverLine({ x, bottom }: { x: number; bottom: number }) {
  return <line x1={x} x2={x} y1={0} y2={bottom} className="stroke-foreground/50" />;
}

/** The selected column: it travels to the next one on a spring, its dot riding the line. */
function Pointer({ x, y, bottom }: { x: number; y: number | null; bottom: number }) {
  const travels = 'transition-transform duration-snappy ease-spring-snappy';
  return (
    <g className={travels} style={{ transform: `translateX(${x}px)` }}>
      <line x1={0} x2={0} y1={0} y2={bottom} className="stroke-accent" strokeWidth={1.25} />
      {y === null ? null : (
        <g className={travels} style={{ transform: `translateY(${y}px)` }}>
          <circle r={7} className="fill-accent/20" />
          <circle r={3.75} className="fill-accent stroke-surface" strokeWidth={1.5} />
        </g>
      )}
    </g>
  );
}
