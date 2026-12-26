'use client';

// Turns per UTC day over the selected range, one cell a day, Monday at the top. Choosing a day
// lists its conversations; choosing it again shows every day.

import { useCallback, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { About } from '@/components/ui/About';
import type { ContextActivityDay } from '@/lib/api/ownerUsage';
import { cachedDateTimeFormat, cachedNumberFormat } from '@/lib/intlCache';
import { compactCount } from '@/lib/metricFormat';
import {
  heatmapWeeks,
  heatmapWindow,
  type HeatmapCell,
  type HeatmapWeek,
} from './contextInsightsPresent';

const LEVEL_CLASS = [
  'bg-surface-muted',
  'bg-accent/25',
  'bg-accent/45',
  'bg-accent/70',
  'bg-accent',
];

interface Tip {
  day: string;
  tokens: number;
  left: number;
  top: number;
}

/** Roughly the bubble's width, used only to keep it inside the viewport. */
const TIP_WIDTH = 168;
/** How far the bubble stays from a window edge. */
const EDGE = 8;

export function ContextActivityHeatmap({
  since,
  until,
  activity,
  selected,
  onSelect,
}: {
  since: string;
  until: string;
  activity: ContextActivityDay[];
  selected: string | null;
  onSelect: (day: string | null) => void;
}) {
  const { t, locale } = useLocale();
  const [page, setPage] = useState(0);
  const [tip, setTip] = useState<Tip | null>(null);
  // The grid clips its overflow, so the bubble is drawn outside it, above the cell and pulled back
  // inside the viewport at an edge.
  // The handlers sit on the grid, because a periodic re-read replaces the cells, and a removed cell
  // would read as the pointer leaving.
  const show = useCallback(
    (target: Element | null) => {
      const day = target?.closest('[data-day]')?.getAttribute('data-day');
      const entry = day ? activity.find((candidate) => candidate.day === day) : undefined;
      if (!day || !entry || entry.turns === 0 || !target) {
        setTip(null);
        return;
      }
      const box = target.getBoundingClientRect();
      const half = TIP_WIDTH / 2;
      setTip({
        day,
        tokens: entry.prompt_tokens,
        left: Math.min(
          Math.max(box.left + box.width / 2, half + EDGE),
          window.innerWidth - half - EDGE,
        ),
        top: box.top,
      });
    },
    [activity],
  );
  const weeks = heatmapWeeks(since, until, activity);
  const view = heatmapWindow(weeks, page);
  if (weeks.length === 0) return null;
  const first = view.weeks[0];
  const last = view.weeks[view.weeks.length - 1];
  return (
    <HeatmapFrame
      tip={tip ? <CellTip tip={tip} /> : null}
      onPoint={show}
      pager={
        view.partial ? (
          <span className="flex flex-wrap items-center gap-2">
            <span>
              {t('contextInsights.heatmap.window', {
                from: first.start,
                to: last.cells[6].day,
              })}
            </span>
            <button
              type="button"
              disabled={view.page >= view.pages - 1}
              onClick={() => setPage(view.page + 1)}
              className="ui-button ui-button-ghost px-2 py-0.5 text-[12px] disabled:opacity-50"
            >
              {t('contextInsights.heatmap.earlier')}
            </button>
            <button
              type="button"
              disabled={view.page === 0}
              onClick={() => setPage(view.page - 1)}
              className="ui-button ui-button-ghost px-2 py-0.5 text-[12px] disabled:opacity-50"
            >
              {t('contextInsights.heatmap.later')}
            </button>
          </span>
        ) : null
      }
    >
      {view.weeks.map((week, index) => (
        <div key={week.start} className="flex shrink-0 flex-col gap-1">
          {/* As wide as a cell: a month's name runs over the next columns. */}
          <span aria-hidden="true" className="relative h-3 w-3.5">
            <span className="absolute left-0 top-0 whitespace-nowrap text-[12px] leading-3 text-muted">
              {monthLabel(week, view.weeks[index - 1], view.weeks[index + 1], locale)}
            </span>
          </span>
          {week.cells.map((cell) => (
            <Cell
              key={cell.day}
              cell={cell}
              selected={selected === cell.day}
              onSelect={onSelect}
              onTip={show}
            />
          ))}
        </div>
      ))}
    </HeatmapFrame>
  );
}

/** Everything about the heatmap but its weeks, which it stands without until they are read. */
export function HeatmapFrame({
  children,
  pager,
  tip,
  onPoint,
}: {
  children?: ReactNode;
  pager?: ReactNode;
  tip?: ReactNode;
  /** The pointer is over this element of the grid, or has left it. */
  onPoint?: (target: Element | null) => void;
}) {
  const { t } = useLocale();
  return (
    <section
      aria-label={t('contextInsights.heatmap')}
      aria-busy={!children}
      className="bg-surface px-4 py-4"
    >
      <div className="flex items-center gap-1">
        <h3 className="text-sm font-medium leading-5 text-foreground">
          {t('contextInsights.heatmap')}
        </h3>
        <About name={t('contextInsights.heatmap')}>{t('contextInsights.heatmap.note')}</About>
      </div>
      <div
        className="mt-3 flex items-start gap-1 overflow-x-auto pb-1"
        onPointerOver={(event) => onPoint?.(event.target as Element)}
        onPointerLeave={() => onPoint?.(null)}
      >
        <WeekdayLabels />
        {children}
      </div>
      {tip}
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[12px] text-secondary">
        <span className="flex items-center gap-1" aria-hidden="true">
          {t('contextInsights.heatmap.less')}
          {LEVEL_CLASS.map((className) => (
            <span key={className} className={`h-2.5 w-2.5 rounded-sm ${className}`} />
          ))}
          {t('contextInsights.heatmap.more')}
        </span>
        {pager}
      </div>
    </section>
  );
}

const CELL = 'h-3.5 w-3.5 rounded-sm [@media(pointer:coarse)]:h-5 [@media(pointer:coarse)]:w-5';
/** 2026-10-26 was a Monday: the rows' weekdays, named in the reader's language. */
const WEEK_OF = [
  '2026-10-26',
  '2026-10-27',
  '2026-10-28',
  '2026-10-29',
  '2026-10-30',
  '2026-10-31',
  '2026-11-01',
];

/** Monday, Wednesday and Friday named beside their rows (UTC days), each as tall as a cell. */
function WeekdayLabels() {
  const { locale } = useLocale();
  const format = cachedDateTimeFormat(locale, 'heatmapWeekday', {
    weekday: 'short',
    timeZone: 'UTC',
  });
  return (
    <div aria-hidden="true" className="flex shrink-0 flex-col gap-1 pr-1 text-[12px] text-muted">
      <span className="h-3" />
      {WEEK_OF.map((day, index) => (
        <span
          key={day}
          className="flex h-3.5 w-7 items-center whitespace-nowrap leading-none [@media(pointer:coarse)]:h-5"
        >
          {index % 2 === 0 && index < 6 ? format.format(new Date(`${day}T00:00:00Z`)) : ''}
        </span>
      ))}
    </div>
  );
}

/** The month a week column starts, where the month changes; never on two columns in a row. */
function monthLabel(
  week: HeatmapWeek,
  previous: HeatmapWeek | undefined,
  next: HeatmapWeek | undefined,
  locale: string,
): string {
  const first = week.cells.find((cell) => cell.inRange) ?? week.cells[0];
  const before = previous
    ? (previous.cells.find((cell) => cell.inRange) ?? previous.cells[0])
    : null;
  if (before && before.day.slice(0, 7) === first.day.slice(0, 7)) return '';
  // A first column whose month ends at once leaves the name to the next one.
  const after = next ? (next.cells.find((cell) => cell.inRange) ?? next.cells[0]) : null;
  if (!before && after && after.day.slice(0, 7) !== first.day.slice(0, 7)) return '';
  return cachedDateTimeFormat(locale, 'heatmapMonth', {
    month: 'short',
    timeZone: 'UTC',
  }).format(new Date(`${first.day}T00:00:00Z`));
}

function Cell({
  cell,
  selected,
  onSelect,
  onTip,
}: {
  cell: HeatmapCell;
  selected: boolean;
  onSelect: (day: string | null) => void;
  onTip: (target: Element | null) => void;
}) {
  const { t, locale } = useLocale();
  const base = CELL;
  if (!cell.inRange) return <span aria-hidden="true" className={`${base} opacity-0`} />;
  const entry = cell.activity;
  if (!entry || entry.turns === 0) {
    return (
      <span
        title={t('contextInsights.heatmap.empty', { day: cell.day })}
        className={`${base} ${LEVEL_CLASS[0]}`}
      />
    );
  }
  const count = cachedNumberFormat(locale);
  const label = t('contextInsights.heatmap.cell', {
    day: cell.day,
    tokens: compactCount(entry.prompt_tokens),
    turns: count.format(entry.turns),
    conversations: count.format(entry.conversations),
    requests: count.format(entry.main_requests),
    compactions: count.format(entry.compactions),
  });
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={selected}
      data-day={cell.day}
      onFocus={(event) => onTip(event.currentTarget)}
      onBlur={() => onTip(null)}
      onClick={() => onSelect(selected ? null : cell.day)}
      className={`${base} ${LEVEL_CLASS[cell.level]} ui-focus-ring ${
        selected ? 'outline outline-2 outline-offset-1 outline-foreground/40' : ''
      }`}
    />
  );
}

/** Hidden from assistive technology: the cell's label already says the same. */
function CellTip({ tip }: { tip: Tip }) {
  const { t, locale } = useLocale();
  const date = cachedDateTimeFormat(locale, 'heatmapTipDate', {
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(`${tip.day}T00:00:00Z`));
  const amount = t('contextInsights.heatmap.cellTokens', {
    tokens: cachedNumberFormat(locale).format(tip.tokens),
  });
  return (
    <span
      role="tooltip"
      style={{ left: tip.left, top: tip.top, transform: 'translate(-50%, -100%)' }}
      className="pointer-events-none fixed z-30 mb-1.5 w-max max-w-[14rem] rounded-lg bg-foreground px-2.5 py-1.5 text-left text-[12px] leading-tight text-surface shadow-lg"
    >
      <span className="block font-medium">{date}</span>
      <span className="block tabular-nums">{amount}</span>
    </span>
  );
}
