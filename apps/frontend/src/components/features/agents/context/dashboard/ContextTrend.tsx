'use client';

// How each request's context was made up, by request or by turn. Adapted from bowenliang123/dsh-
// context `trendChart.tsx`, `trendOverview.tsx` and `trendDurationCurve.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). The stacked areas are the recorded content (estimate);
// the line on top is the input the provider reported (exact), and a gap below it is hatched.

import { useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { Disclosing } from '@/components/ui/Disclosing';
import type { ContextPointApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import type { CardNote } from '../CardInfo';
import { DashCard, TOOLBAR } from './DashCard';
import {
  localOf,
  stepColumn,
  deltaColumns,
  maxima,
  trendColumns,
  withoutDrops,
  withWindows,
  type Maxima,
  type TrendColumn,
} from './trendModel';
import {
  AdvancedControls,
  GranularityControl,
  TrendControls,
  type TrendState,
} from './TrendControls';
import { TrendLegend } from './TrendLegend';
import { TrendPlot, columnX } from './TrendPlot';
import { TrendTip, TrendWords } from './TrendTip';
import { useColumnCard } from './useColumnCard';
import { DNA_MAX_COLUMNS, useDnaBands } from './useDnaBands';
import { useTrendWindow } from './useTrendWindow';
import { useWidth } from '@/lib/useWidth';

/**
 * The y-scale: Total has room for the window's line, Adaptive fits the requests shown, and Delta
 * leaves out the drops at compactions, which would flatten every other change.
 */
function trendScale(columns: TrendColumn[], state: TrendState, from: number, to: number): Maxima {
  const shown = state.adaptive ? columns.slice(from, to + 1) : columns;
  const scale = maxima(shown);
  if (state.mode === 'delta')
    return { ...maxima(withoutDrops(shown)), durationMs: scale.durationMs };
  return state.adaptive ? scale : { ...scale, total: withWindows(scale.total, columns) };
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
  generatedAt,
  points,
  keys,
  selected,
  onSelect,
  footer,
}: {
  jobId: string;
  /** When the view was read: the newest turn's bands are read again with it. */
  generatedAt: string;
  points: ContextPointApi[];
  keys: string[];
  selected: number | null;
  onSelect: (index: number) => void;
  /** What stands under the chart: the selected request, then the largest jumps. */
  footer: ReactNode;
}) {
  const { t } = useLocale();
  const [state, setState] = useState<TrendState>({
    granularity: 'step',
    mode: 'total',
    adaptive: false,
    overlay: 'none',
    view: 'areas',
  });
  const [advanced, setAdvanced] = useState(false);
  const advancedId = useId();
  const plotRef = useRef<HTMLDivElement>(null);
  const width = Math.max(240, useWidth(plotRef) || 600);
  const columns = useMemo(() => {
    const base = trendColumns(points, state.granularity);
    return state.mode === 'delta' ? deltaColumns(base) : base;
  }, [points, state.granularity, state.mode]);
  const n = columns.length;
  const { from, to, overview, toggleOverview, selectedAt } = useTrendWindow({
    columns,
    points,
    selected,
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
  const visible = useMemo(() => columns.slice(from, to + 1), [columns, from, to]);
  const delta = state.mode === 'delta';
  const scale = trendScale(columns, state, from, to);
  const hasDuration = scale.durationMs > 0;
  // Overview would draw thousands of bands, so DNA stays off there.
  const dnaAllowed = !overview && state.granularity === 'step' && visible.length <= DNA_MAX_COLUMNS;
  const dnaOn = state.view === 'dna' && dnaAllowed;
  const dna = useDnaBands(jobId, dnaOn ? visible : [], {
    generatedAt,
    newestTurn: points.at(-1)?.turn_no ?? null,
  });
  const selectedLocal = localOf(selectedAt, from, to);
  const picked = selectedLocal >= 0 ? selectedLocal : null;
  const { hovered, carded, onHover, hold, onPointerDown } = useColumnCard(
    plotRef,
    visible.length,
    picked,
  );
  const shown = hovered ?? picked;
  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    const next = stepColumn(selectedAt, n, event.key === 'ArrowRight' ? 1 : -1);
    // Nothing is drawn to move along; leave the key to the page.
    if (next < 0) return;
    event.preventDefault();
    hold('keys');
    onSelect(columns[next].index);
  };
  const tip = { keys, delta, granularity: state.granularity, overlay: state.overlay };
  return (
    <DashCard
      title={t('dashboard.trend.title')}
      notes={trendNotes(t)}
      aside={<GranularityControl value={state.granularity} update={update} />}
    >
      <Disclosing open={advanced}>
        <div className={`${TOOLBAR} mb-3`}>
          <TrendControls
            state={state}
            overview={overview}
            hasPoints={n > 0}
            onOverview={showOverview}
            advanced={advanced}
            onAdvanced={setAdvanced}
            advancedId={advancedId}
            dnaAllowed={dnaAllowed}
            hasDuration={hasDuration}
          />
          <Showing from={from} to={to} count={n} />
        </div>
        <AdvancedControls
          id={advancedId}
          open={advanced}
          state={state}
          update={update}
          dnaAllowed={dnaAllowed}
          hasDuration={hasDuration}
          overview={overview}
        />
      </Disclosing>
      <div
        ref={plotRef}
        tabIndex={0}
        role="group"
        aria-label={t('dashboard.trend.aria', { count: n })}
        onKeyDown={onKey}
        onPointerDown={onPointerDown}
        onBlur={() => hold(null)}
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
            granularity={state.granularity}
            overlay={state.overlay}
            dna={dnaOn ? dna.bands : null}
            selected={picked}
            hover={hovered}
            onHover={onHover}
            onPick={(i) => {
              hold('press');
              onSelect(visible[i].index);
            }}
          />
        )}
        {shown === null ? null : <TrendWords column={visible[shown]} {...tip} />}
        {carded === null ? null : (
          <TrendTip
            column={visible[carded]}
            at={columnX(carded, visible.length, width)}
            width={width}
            {...tip}
          />
        )}
      </div>
      <TrendLegend
        keys={keys}
        columns={columns}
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

/** Which of the columns are drawn. */
function Showing({ from, to, count }: { from: number; to: number; count: number }) {
  const { t, locale } = useLocale();
  if (count === 0) return null;
  return (
    <p className="text-[12px] tabular-nums text-secondary">
      {t('dashboard.trend.window', {
        from: (from + 1).toLocaleString(locale),
        to: (to + 1).toLocaleString(locale),
        count: count.toLocaleString(locale),
      })}
    </p>
  );
}
