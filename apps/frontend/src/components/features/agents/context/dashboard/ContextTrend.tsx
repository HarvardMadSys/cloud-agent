'use client';

// How each request's context was made up, by request or by turn. Adapted from bowenliang123/dsh-
// context `trendChart.tsx`, `trendOverview.tsx`, `trendDurationCurve.tsx` and `trendDnaBars.tsx`
// (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001). The stacked areas are the recorded
// content (estimate); the line on top is the input the provider reported (exact), and a gap below
// it is hatched. A request whose profile kept no categories breaks the areas instead of drawing
// zero.

import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from 'react';
import { useLocale } from '@/components/providers';
import { TERM_CLASS } from '@/components/ui/Term';
import type { ContextPointApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { formatDuration, formatTokens } from '@/lib/metricFormat';
import { signedTokens } from '../contextPresent';
import type { CardNote } from '../CardInfo';
import { DashCard } from './DashCard';
import { HATCH, labelOf, swatchOf } from './palette';
import { AXIS_W, TokenAxis, UnitemizedGap, WindowLine } from './TrendMarks';
import {
  clampWindow,
  columnOf,
  gapRuns,
  windowRuns,
  withWindows,
  localOf,
  stepColumn,
  dnaDelta,
  deltaColumns,
  initialWindow,
  lineRuns,
  maxima,
  restoreBrowsingWindow,
  savedRangeOf,
  type SavedRange,
  stackedRuns,
  trendColumns,
  type DnaItems,
  type Granularity,
  type Maxima,
  type TrendColumn,
  windowAround,
} from './trendModel';
import { AdvancedControls, TrendControls, type Overlay, type TrendState } from './TrendControls';
import { DNA_MAX_COLUMNS, FOLDED_KEY, useDnaBands } from './useDnaBands';
import { useWidth } from './useWidth';

const H = 184;
const PAD_TOP = 10;
/** Keeps the last request's dot inside the plot. */
const PAD_RIGHT = 4;

/**
 * The browsing window, and Overview as the whole conversation shown over it. Overview remembers the
 * columns that were being browsed and puts them back, translated to the current granularity and to
 * a request picked meanwhile.
 */
function useWindowView({
  columns,
  points,
  selected,
  conversationKey,
  granularity,
}: {
  columns: TrendColumn[];
  points: ContextPointApi[];
  selected: number | null;
  conversationKey: string;
  granularity: Granularity;
}) {
  const n = columns.length;
  const [win, setWin] = useState(() => initialWindow(n));
  const [overview, setOverview] = useState(false);
  // The effects below read these refs, so that toggling Overview never looks like an append, a pick
  // or a granularity change.
  const overviewRef = useRef(overview);
  overviewRef.current = overview;
  const granularityRef = useRef(granularity);
  granularityRef.current = granularity;
  const columnsRef = useRef(columns);
  columnsRef.current = columns;
  const saved = useRef<SavedRange | null>(null);
  // A new conversation starts over.
  useEffect(() => {
    saved.current = null;
    setWin(initialWindow(columns.length));
    setOverview(false);
    // Not `columns.length`: an append must not discard the window saved before Overview was on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationKey]);
  // New requests show the latest, unless Overview is holding the whole history.
  useEffect(() => {
    if (!overviewRef.current) setWin(initialWindow(n));
  }, [n]);
  useEffect(() => {
    setWin(initialWindow(n));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [granularity]);
  // A request picked elsewhere is brought into view, by turn as the column that holds it. While
  // Overview is on, only the saved range moves. What counts is the request's identity: a change of
  // granularity remaps every column without anyone picking a request.
  const selectedAt = columnOf(columns, points, selected);
  const selectedAtRef = useRef(selectedAt);
  selectedAtRef.current = selectedAt;
  const latestRequest = points.at(-1)?.index ?? null;
  const latestRequestRef = useRef(latestRequest);
  latestRequestRef.current = latestRequest;
  const lastPick = useRef({ selected, latest: latestRequest });
  useEffect(() => {
    const previous = lastPick.current;
    const latestAdvanced =
      previous.latest !== latestRequestRef.current &&
      previous.selected === previous.latest &&
      selected === latestRequestRef.current;
    lastPick.current = { selected, latest: latestRequestRef.current };
    if (overviewRef.current) {
      const at = selectedAtRef.current;
      if (latestAdvanced || selected === null || at < 0) return;
      const current = restoreBrowsingWindow(
        saved.current,
        columnsRef.current,
        granularityRef.current,
      );
      const around = windowAround(current.from, current.to, at, columnsRef.current.length);
      if (around.from !== current.from || around.to !== current.to)
        saved.current = savedRangeOf(
          columnsRef.current,
          around.from,
          around.to,
          granularityRef.current,
        );
      return;
    }
    setWin((current) =>
      windowAround(current.from, current.to, selectedAtRef.current, columnsRef.current.length),
    );
    // Only an actual pick may move the window: not a refresh that rebuilds equal columns, nor a
    // change of mode or granularity.
  }, [selected]);
  const browsing = clampWindow(win.from, win.to, n);
  const shown = overview ? { from: 0, to: Math.max(0, n - 1) } : browsing;
  const toggleOverview = (next: boolean) => {
    if (next === overviewRef.current) return;
    if (next) {
      saved.current = savedRangeOf(columns, browsing.from, browsing.to, granularity);
    } else {
      setWin(restoreBrowsingWindow(saved.current, columns, granularity));
      saved.current = null;
    }
    setOverview(next);
  };
  return { ...shown, overview, toggleOverview, selectedAt };
}

/** The y-scale: Total has room for the window's line, Adaptive fits the requests shown. */
function trendScale(columns: TrendColumn[], state: TrendState, from: number, to: number): Maxima {
  if (state.adaptive) return maxima(columns, from, to);
  const scale = maxima(columns);
  return state.mode === 'delta' ? scale : { ...scale, total: withWindows(scale.total, columns) };
}

/** The card's notes: what is drawn, each view's meaning, and what none of it shows. */
function trendNotes(t: Translator): CardNote[] {
  return [
    { text: t('dashboard.trend.areasTip') },
    { text: t('dashboard.trend.note') },
    { text: t('dashboard.selected.providerTip') },
    { term: t('dashboard.window.uncoveredShort'), text: t('dashboard.trend.gapTip') },
    { term: t('dashboard.trend.windowLegend'), text: t('dashboard.trend.windowTip') },
    { term: t('dashboard.trend.overview'), text: t('dashboard.trend.overviewTip') },
    { text: t('dashboard.trend.deltaTip') },
    { text: `${t('dashboard.trend.dnaTip')} ${t('dashboard.trend.dnaNote')}` },
    { term: t('dashboard.trend.duration'), text: t('dashboard.trend.durationTip') },
    { text: t('dashboard.trend.adaptiveTip') },
  ];
}

export function ContextTrend({
  jobId,
  conversationKey,
  points,
  keys,
  selected,
  onSelect,
  footer,
}: {
  jobId: string;
  conversationKey: string;
  points: ContextPointApi[];
  keys: string[];
  selected: number | null;
  onSelect: (index: number) => void;
  /** The selected request's strip, drawn under the chart. */
  footer: React.ReactNode;
}) {
  const { t, locale } = useLocale();
  const [state, setState] = useState<TrendState>({
    granularity: 'step',
    mode: 'total',
    adaptive: false,
    overlay: 'none',
    view: 'areas',
  });
  const [hover, setHover] = useState<number | null>(null);
  const [advanced, setAdvanced] = useState(false);
  const advancedId = useId();
  const plotRef = useRef<HTMLDivElement>(null);
  const width = Math.max(240, useWidth(plotRef) || 600);
  const columns = useMemo(() => {
    const base = trendColumns(points, state.granularity);
    return state.mode === 'delta' ? deltaColumns(base) : base;
  }, [points, state.granularity, state.mode]);
  const n = columns.length;
  const { from, to, overview, toggleOverview, selectedAt } = useWindowView({
    columns,
    points,
    selected,
    conversationKey,
    granularity: state.granularity,
  });
  // These two only make sense over a window, so choosing either leaves Overview.
  const update = (patch: Partial<TrendState>) => {
    setState((current) => ({ ...current, ...patch }));
    if (patch.view === 'dna' || patch.adaptive === true) toggleOverview(false);
  };
  // Overview leaves the window-only view and scale first; turning it off restores only the range.
  const showOverview = (next: boolean) => {
    if (next) setState((current) => ({ ...current, view: 'areas', adaptive: false }));
    toggleOverview(next);
  };
  const visible = columns.slice(from, to + 1);
  const delta = state.mode === 'delta';
  const scale = trendScale(columns, state, from, to);
  // Overview would draw thousands of bands, so DNA stays off there.
  const dnaAllowed = !overview && state.granularity === 'step' && visible.length <= DNA_MAX_COLUMNS;
  const dnaOn = state.view === 'dna' && dnaAllowed;
  const dna = useDnaBands(jobId, conversationKey, dnaOn ? visible.map((c) => c.index) : []);
  const selectedLocal = localOf(selectedAt, from, to);
  const shown = hover ?? (selectedLocal >= 0 ? selectedLocal : null);
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    const next = stepColumn(selectedAt, n, event.key === 'ArrowRight' ? 1 : -1);
    // Nothing is drawn to move along; leave the key to the page.
    if (next < 0) return;
    event.preventDefault();
    onSelect(columns[next].index);
  };
  const controls = (
    <TrendControls
      state={state}
      overview={overview}
      hasPoints={n > 0}
      onOverview={showOverview}
      update={update}
      advanced={advanced}
      onAdvanced={setAdvanced}
      advancedId={advancedId}
      dnaAllowed={dnaAllowed}
      hasDuration={scale.durationMs > 0}
    />
  );
  return (
    <DashCard title={t('dashboard.trend.title')} notes={trendNotes(t)} aside={controls}>
      <AdvancedControls
        id={advancedId}
        open={advanced}
        state={state}
        update={update}
        dnaAllowed={dnaAllowed}
        hasDuration={scale.durationMs > 0}
        overview={overview}
      />
      <div
        ref={plotRef}
        tabIndex={0}
        role="group"
        aria-label={t('dashboard.trend.aria', { count: n })}
        onKeyDown={onKey}
        className="ui-focus-ring relative rounded"
      >
        {n === 0 ? (
          <p className="py-8 text-center text-xs text-secondary">{t('context.empty')}</p>
        ) : (
          <TrendPlot
            visible={visible}
            keys={keys}
            width={width}
            scale={scale}
            delta={delta}
            overlay={state.overlay}
            dna={dnaOn ? dna.bands : null}
            shown={shown}
            onHover={setHover}
            onPick={(i) => onSelect(visible[i].index)}
          />
        )}
        {shown !== null && visible[shown] ? (
          <TrendTip
            column={visible[shown]}
            keys={keys}
            delta={delta}
            granularity={state.granularity}
            overlay={state.overlay}
          />
        ) : null}
      </div>
      {n > 0 ? (
        <p className="mt-1 text-[12px] tabular-nums text-muted">
          {t('dashboard.trend.window', {
            from: (from + 1).toLocaleString(locale),
            to: (to + 1).toLocaleString(locale),
            count: n.toLocaleString(locale),
          })}
        </p>
      ) : null}
      <Legend
        keys={keys}
        visible={visible}
        top={scale.total}
        delta={delta}
        dna={dnaOn ? dna : null}
        overlay={state.overlay}
      />
      {footer}
    </DashCard>
  );
}

function TrendPlot({
  visible,
  keys,
  width,
  scale,
  delta,
  overlay,
  dna,
  shown,
  onHover,
  onPick,
}: {
  visible: TrendColumn[];
  keys: string[];
  width: number;
  scale: Maxima;
  delta: boolean;
  overlay: Overlay;
  dna: ReadonlyMap<number, DnaItems> | null;
  shown: number | null;
  onHover: (i: number | null) => void;
  onPick: (i: number) => void;
}) {
  const span = delta ? Math.max(1, scale.up + scale.down) : Math.max(1, scale.total);
  const zeroY = delta ? PAD_TOP + ((H - PAD_TOP) * scale.up) / span : H;
  const y = (value: number) => zeroY - (value / span) * (H - PAD_TOP);
  const plot = Math.max(1, width - AXIS_W - PAD_RIGHT);
  const pitch = visible.length > 1 ? plot / (visible.length - 1) : plot;
  const x = (i: number) => AXIS_W + (visible.length > 1 ? i * pitch : plot / 2);
  const patternId = `gap-${useId().replace(/:/g, '')}`;
  const durationScale = Math.max(1, scale.durationMs);
  const dy = (ms: number) => H - (ms / durationScale) * (H - PAD_TOP);
  const pick = (clientX: number, rect: DOMRect) => {
    const ratio = (clientX - rect.left - AXIS_W) / plot;
    const i = Math.round(ratio * Math.max(0, visible.length - 1));
    return Math.max(0, Math.min(visible.length - 1, i));
  };
  let body: React.ReactNode;
  if (dna) {
    body = (
      <DnaColumns
        visible={visible.map((c) => c.index)}
        bands={dna}
        delta={delta}
        x={x}
        y={y}
        width={Math.max(2, Math.min(14, pitch * 0.8))}
      />
    );
  } else {
    body = (
      <>
        {stackedRuns(visible, keys, x, y).map((area) =>
          area.polygons.map((polygon, i) => (
            <polygon
              key={`${area.key}-${i}`}
              points={polygon}
              className={swatchOf(area.key).fill}
            />
          )),
        )}
        {delta ? null : <UnitemizedGap id={patternId} columns={visible} x={x} y={y} />}
      </>
    );
  }
  let dots: React.ReactNode = null;
  if (visible.length <= 80) {
    dots = visible.map((column, i) =>
      column.observed === null ? null : (
        <circle
          key={column.index}
          cx={x(i)}
          cy={y(column.observed)}
          r={1.8}
          className="fill-foreground"
        />
      ),
    );
  }
  let durations: React.ReactNode = null;
  if (overlay === 'duration') {
    const steps = lineRuns(
      visible.map((c) => c.stepMs),
      x,
      dy,
    );
    durations = (
      <>
        {steps.map((run, i) => (
          <polyline
            key={`s${i}`}
            points={run}
            className="fill-none stroke-amber-500"
            strokeDasharray="4 3"
            strokeWidth={1.25}
          />
        ))}
      </>
    );
  }
  return (
    <svg
      width={width}
      height={H + 6}
      className="block cursor-crosshair overflow-visible"
      aria-hidden="true"
      onPointerMove={(event: PointerEvent<SVGSVGElement>) =>
        onHover(pick(event.clientX, event.currentTarget.getBoundingClientRect()))
      }
      onPointerLeave={() => onHover(null)}
      onClick={(event) => onPick(pick(event.clientX, event.currentTarget.getBoundingClientRect()))}
    >
      <TokenAxis
        up={delta ? scale.up : scale.total}
        down={delta ? scale.down : 0}
        delta={delta}
        width={width}
        y={y}
      />
      {body}
      {delta ? null : <WindowLine columns={visible} top={scale.total} width={width} x={x} y={y} />}
      {lineRuns(
        visible.map((c) => c.observed),
        x,
        y,
      ).map((run, i) => (
        <polyline key={i} points={run} className="fill-none stroke-foreground" strokeWidth={1.25} />
      ))}
      {dots}
      {visible.map((column, i) =>
        column.afterCompaction ? <CompactionMark key={`c${column.index}`} x={x(i)} /> : null,
      )}
      {durations}
      {shown !== null ? (
        <line x1={x(shown)} x2={x(shown)} y1={0} y2={H} className="stroke-accent" strokeWidth={1} />
      ) : null}
    </svg>
  );
}

function CompactionMark({ x }: { x: number }) {
  return (
    <g>
      <line x1={x} x2={x} y1={PAD_TOP} y2={H} className="stroke-rose-400" strokeDasharray="3 3" />
      <path d={`M${x - 4},0 L${x + 4},0 L${x},6 Z`} className="fill-rose-400" />
    </g>
  );
}

function TrendTip({
  column,
  keys,
  delta,
  granularity,
  overlay,
}: {
  column: TrendColumn;
  keys: string[];
  delta: boolean;
  granularity: Granularity;
  overlay: Overlay;
}) {
  const { t } = useLocale();
  const sign = (v: number) => (delta ? signedTokens(v, formatTokens) : formatTokens(v));
  return (
    <div className="mt-1 rounded-md border border-border bg-surface-raised px-2 py-1 text-[12px] shadow-card">
      <p className="font-medium tabular-nums text-foreground">
        {granularity === 'turn'
          ? t('dashboard.trend.tipTurn', { turn: column.turnNo, requests: column.requests })
          : t('dashboard.trend.tipStep', { index: column.index + 1, turn: column.turnNo })}
        {' · '}
        {column.observed === null
          ? t('context.sizeNotReported')
          : `${t('dashboard.trend.observed')} ${sign(column.observed)}`}
      </p>
      {column.cats ? (
        <p className="tabular-nums text-foreground">
          {/* The line above is reported; what follows is not, and says so. */}
          <span className="text-secondary">{t('dashboard.window.parts')}</span>{' '}
          {keys
            .map((key, k) => ({ key, value: column.cats![k] }))
            .filter((part) => part.value !== 0)
            .map((part) => `${t(labelOf(part.key))} ${sign(part.value)}`)
            .join(' · ')}
        </p>
      ) : (
        <p className="text-secondary">{t('dashboard.trend.noCategories')}</p>
      )}
      {overlay === 'duration' ? (
        <p className="text-secondary">
          {column.stepMs !== null
            ? t('dashboard.trend.stepTime', { ms: formatDuration(column.stepMs) ?? '—' })
            : t('dashboard.trend.noDuration')}
        </p>
      ) : null}
    </div>
  );
}

function Legend({
  keys,
  visible,
  top,
  delta,
  dna,
  overlay,
}: {
  keys: string[];
  visible: TrendColumn[];
  /** The scale's top in Total: a larger window is above the plot. */
  top: number;
  delta: boolean;
  /** The items drawn, while DNA is on. */
  dna: ReturnType<typeof useDnaBands> | null;
  overlay: Overlay;
}) {
  const { t } = useLocale();
  const missing = visible.filter((column) => !column.cats).length;
  // In Delta a gap is also the change to or from such a request.
  const unsized = delta ? 0 : visible.filter((column) => column.observed === null).length;
  const folded = dna !== null && [...dna.bands.values()].some((v) => v[0]?.[0] === FOLDED_KEY);
  // The window and the gap are drawn in Total only, the gap only over areas.
  const windows = delta ? [] : [...new Set(windowRuns(visible).map((run) => run.window))];
  const gap = !delta && dna === null && gapRuns(visible, Number, Number).length > 0;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-secondary">
      {keys.map((key) => (
        <span key={key} className="inline-flex items-center gap-1">
          <span aria-hidden="true" className={`h-2 w-2 rounded-sm ${swatchOf(key).bg}`} />
          {t(labelOf(key))}
        </span>
      ))}
      <span className="inline-flex items-center gap-1">
        <span aria-hidden="true" className="h-0.5 w-3 bg-foreground" />
        {t('dashboard.trend.observedLegend')}
      </span>
      {gap ? (
        <span className="inline-flex items-center gap-1" title={t('dashboard.trend.gapTip')}>
          <span aria-hidden="true" className={`h-2 w-3 rounded-sm ${HATCH}`} />
          <span className={TERM_CLASS}>{t('dashboard.window.uncoveredShort')}</span>
        </span>
      ) : null}
      {windows.map((window) => (
        <span key={window} className="inline-flex items-center gap-1">
          <span aria-hidden="true" className="w-3 border-t border-dashed border-muted" />
          {t(window > top ? 'dashboard.trend.windowAbove' : 'dashboard.trend.windowLegend')}
          <span className="tabular-nums text-foreground">{formatTokens(window)}</span>
        </span>
      ))}
      {overlay === 'duration' ? (
        <span className="inline-flex items-center gap-1">
          <span aria-hidden="true" className="h-0.5 w-3 bg-amber-500" />
          {t('dashboard.trend.durationLegend')}
        </span>
      ) : null}
      {folded ? (
        <span className="inline-flex items-center gap-1">
          <span aria-hidden="true" className={`h-2 w-2 rounded-sm ${swatchOf(FOLDED_KEY).bg}`} />
          {t('dashboard.cat.folded')}
        </span>
      ) : null}
      {missing > 0 ? <span>{t('dashboard.trend.missing', { count: missing })}</span> : null}
      {unsized > 0 ? <span>{t('dashboard.trend.unsized', { count: unsized })}</span> : null}
      {dna?.loading ? <span>{t('dashboard.trend.dnaLoading')}</span> : null}
    </div>
  );
}

function DnaColumns({
  visible,
  bands,
  delta,
  x,
  y,
  width,
}: {
  visible: number[];
  bands: ReadonlyMap<number, DnaItems>;
  delta: boolean;
  x: (i: number) => number;
  y: (value: number) => number;
  width: number;
}) {
  return (
    <>
      {visible.map((index, i) => {
        const items = bands.get(index);
        if (!items) return null;
        const previous = i > 0 ? (bands.get(visible[i - 1]) ?? null) : null;
        const stacks = dnaStacks(items, delta ? previous : null, delta);
        return stacks.map(({ items: stack, dir }) => {
          let acc = 0;
          return stack.map(([key, category, tokens]) => {
            const from = acc;
            acc += tokens * dir;
            const top = Math.min(y(from), y(acc));
            const height = Math.max(0.5, Math.abs(y(from) - y(acc)));
            return (
              <rect
                key={`${index}-${dir}-${key}`}
                x={x(i) - width / 2}
                y={top}
                width={width}
                height={height}
                className={`${swatchOf(category).fill} stroke-surface`}
                strokeWidth={0.3}
              />
            );
          });
        });
      })}
    </>
  );
}

function dnaStacks(
  items: DnaItems,
  previous: DnaItems | null,
  delta: boolean,
): { items: DnaItems; dir: 1 | -1 }[] {
  if (!delta) return [{ items, dir: 1 }];
  const change = dnaDelta(items, previous);
  return [
    { items: change.up, dir: 1 },
    { items: change.down, dir: -1 },
  ];
}
