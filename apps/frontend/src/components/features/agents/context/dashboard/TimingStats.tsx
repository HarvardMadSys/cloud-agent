'use client';

// Timing Stats: where the executions' time went, as a share bar with the
// conversation's Elapsed over the bar and a strip of the time in order.
// Elapsed is the Trajectory's number (the same attempts, summed),
// so the two tabs show one length. The bar divides it: the slices below
// divide each execution's recorded span, and Start-up and wrap-up is the rest
// of Elapsed. That slice is drawn only when every turn is loaded, every attempt
// has ended and has its length, and Elapsed is longer than the spans; only then
// does the bar add up to the total. Otherwise the bar is the spans alone, and
// on a partly loaded page the card's notes and the total's tooltip say that
// turns are left out. Layout adapted from
// bowenliang123/dsh-context `statsTiming.tsx` and `timingStrip.tsx`
// (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001). The numbers
// come from `GET …/thread/context/timing` (see `cloud_agent.context.context_timing`):
// tool windows from the event ledger, and the rest of each execution as model
// and harness time together, divided by Claude Code's streamed block times
// where the stream recorded them. Block time that was not measured is listed as
// such, never drawn as 0.

import { useMemo, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { ThreadTimingApi, TimingKind } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatDuration } from '@/lib/metricFormat';
import { useConversationAttempts } from '../../job-detail/conversationMetrics';
import { attemptSum, attemptTotal, leavesOutRuns } from '../../trajectory/attemptTimings';
import { elapsedNote } from '../../trajectory/useTimeBreakdown';
import type { CardNote } from '../CardInfo';
import { useLateContent } from '../lateContent';
import { DashCard, shareText } from './DashCard';
import { ShareBar } from './ShareBar';
import { SliceList, type SliceRow } from './SliceList';
import { TIMING_SWATCH } from './palette';
import { TIMING_DOM_MAX, TIMING_ORDER, bandAt, stripBands, stripGradient } from './timingModel';

const LABEL: Record<TimingKind, TranslationKey> = {
  reasoning: 'dashboard.timing.reasoning',
  text: 'dashboard.timing.text',
  toolarg: 'dashboard.timing.toolarg',
  tools: 'dashboard.timing.tools',
  unsplit: 'dashboard.timing.unsplit',
};

const TIP: Partial<Record<TimingKind, TranslationKey>> = {
  tools: 'metric.toolRuns',
  unsplit: 'dashboard.timing.unsplitTip',
};

/**
 * The conversation's Elapsed as the Trajectory writes it, and the part of it
 * outside the recorded spans: null while an attempt runs, while some attempt
 * has no length or some turn is not loaded, and when Elapsed is not longer.
 * `leftOut` says that Elapsed is short of the whole conversation.
 */
function useElapsed(timing: ThreadTimingApi | null): {
  text: string;
  overheadMs: number | null;
  leftOut: boolean;
} {
  const conversation = useConversationAttempts();
  if (!conversation || conversation.attempts.length === 0)
    return { text: '—', overheadMs: null, leftOut: false };
  const { attempts, partial, live } = conversation;
  const elapsedMs = partial || live ? null : attemptSum(attempts, 'durationMs');
  const overheadMs =
    elapsedMs !== null && timing && elapsedMs > timing.active_ms
      ? elapsedMs - timing.active_ms
      : null;
  return {
    text: attemptTotal(attempts, 'durationMs'),
    overheadMs,
    leftOut: leavesOutRuns(attempts, 'durationMs', partial),
  };
}

/**
 * Rows of the legend: measured kinds, block times that were not measured, and
 * Start-up and wrap-up when `overheadMs` is known. Shares are of the bar.
 */
export function timingRows(
  timing: ThreadTimingApi,
  t: (key: TranslationKey, vars?: Record<string, string | number>) => string,
  overheadMs: number | null = null,
): SliceRow[] {
  const whole = timing.active_ms + (overheadMs ?? 0);
  const blocks = Object.values(timing.blocks).some((count) => count > 0);
  const rows: SliceRow[] = [];
  for (const kind of TIMING_ORDER) {
    const ms = timing.totals[kind] ?? 0;
    const blockKind = kind === 'reasoning' || kind === 'text' || kind === 'toolarg';
    if (blockKind && !blocks) {
      rows.push({
        key: kind,
        bg: TIMING_SWATCH[kind].bg,
        label: t(LABEL[kind]),
        count: t('dashboard.notRecorded'),
        pct: null,
        dim: true,
        tip: t('dashboard.timing.noBlocks'),
      });
      continue;
    }
    if (ms <= 0) continue;
    const tip = TIP[kind];
    rows.push({
      key: kind,
      bg: TIMING_SWATCH[kind].bg,
      label: t(LABEL[kind]),
      count: formatDuration(ms) ?? '—',
      pct: shareText(ms, whole),
      ...(tip ? { tip: t(tip) } : {}),
    });
  }
  if (overheadMs !== null) {
    rows.push({
      key: 'overhead',
      bg: TIMING_SWATCH.overhead.bg,
      label: t('dashboard.timing.overhead'),
      count: formatDuration(overheadMs) ?? '—',
      pct: shareText(overheadMs, whole),
      tip: t('dashboard.timing.overheadTip'),
    });
  }
  return rows;
}

/** The card's notes: what its total and slices time, and what they leave out. */
function timingNotes(timing: ThreadTimingApi | null, overhead: boolean, t: Translator): CardNote[] {
  const notes: CardNote[] = [
    { term: t('dashboard.timing.tools'), text: t('metric.toolRuns') },
    { text: t('dashboard.timing.unsplitTip') },
  ];
  if (overhead) {
    notes.push({ term: t('dashboard.timing.overhead'), text: t('dashboard.timing.overheadTip') });
  }
  if (!timing) return notes;
  if (!Object.values(timing.blocks).some((count) => count > 0)) {
    notes.push({ term: t('dashboard.notRecorded'), text: t('dashboard.timing.noBlocks') });
  }
  if (timing.segments_merged) notes.push({ text: t('dashboard.timing.stripBounded') });
  return notes;
}

export function TimingStats({
  timing,
  loading,
}: {
  timing: ThreadTimingApi | null;
  loading: boolean;
}) {
  const { t, locale } = useLocale();
  const [hover, setHover] = useState<string | null>(null);
  const elapsed = useElapsed(timing);
  const recorded = timing !== null && timing.active_ms > 0;
  const late = useLateContent<HTMLDivElement>(recorded);
  const note = elapsedNote(elapsed.text, elapsed.leftOut);
  const elapsedTip = note
    ? `${t('metric.recordedExecution')} ${t(note)}`
    : t('metric.recordedExecution');
  const notes = timingNotes(timing, elapsed.overheadMs !== null, t);
  notes.unshift({ term: t('dashboard.timing.elapsed'), text: elapsedTip });
  if (!timing || timing.active_ms <= 0) {
    return (
      <DashCard title={t('dashboard.timing.title')} notes={notes}>
        <p className="text-xs text-secondary">
          {t(loading ? 'context.loading' : 'dashboard.timing.empty')}
        </p>
      </DashCard>
    );
  }
  const segments = [
    ...TIMING_ORDER.map((kind) => ({
      key: kind,
      bg: TIMING_SWATCH[kind].bg,
      value: timing.totals[kind] ?? 0,
    })),
    { key: 'overhead', bg: TIMING_SWATCH.overhead.bg, value: elapsed.overheadMs ?? 0 },
  ];
  const counted = (count: number, one: TranslationKey, other: TranslationKey) =>
    count === 1 ? t(one) : t(other, { count: count.toLocaleString(locale) });
  const calls = timing.tool_calls_unpaired;
  if (calls > 0) {
    notes.push({
      text: counted(calls, 'dashboard.timing.unpairedOne', 'dashboard.timing.unpaired'),
    });
  }
  return (
    <DashCard title={t('dashboard.timing.title')} notes={notes}>
      <div ref={late}>
        <ShareBar
          segments={segments}
          total={elapsed.text}
          sub={t('dashboard.timing.elapsed')}
          tip={elapsedTip}
          hoverKey={hover}
          onHoverKey={setHover}
        />
        <SliceList
          rows={timingRows(timing, t, elapsed.overheadMs)}
          hoverKey={hover}
          onHoverKey={setHover}
          label={t('dashboard.timing.title')}
        />
        <TimingStrip timing={timing} hover={hover} onHover={setHover} />
        <p className="mt-1 text-[12px] tabular-nums text-muted">
          {t('dashboard.timing.counts', {
            executions: counted(
              timing.executions,
              'dashboard.timing.executionsOne',
              'dashboard.timing.executions',
            ),
            tools: counted(
              timing.tool_calls,
              'dashboard.timing.toolCallsOne',
              'dashboard.timing.toolCalls',
            ),
          })}
          {calls > 0
            ? ` · ${t('dashboard.timing.untimed', { count: calls.toLocaleString(locale) })}`
            : ''}
        </p>
      </div>
    </DashCard>
  );
}

function TimingStrip({
  timing,
  hover,
  onHover,
}: {
  timing: ThreadTimingApi;
  hover: string | null;
  onHover: (key: string | null) => void;
}) {
  const { t, locale } = useLocale();
  const [tip, setTip] = useState<number | null>(null);
  const model = useMemo(() => stripBands(timing.segments), [timing.segments]);
  const dense = model.bands.length > TIMING_DOM_MAX;
  const base = useMemo(() => (dense ? stripGradient(model.bands, null) : ''), [dense, model]);
  if (model.bands.length === 0) return null;
  const hovered = hover as TimingKind | null;
  const band = tip !== null ? model.bands[tip] : null;
  const words = band
    ? `${t(LABEL[band.kind])} ${formatDuration(band.ms) ?? ''} · ${new Date(band.start).toLocaleTimeString(locale)}`
    : '';
  // No mark at the end: the strip's length is the recorded spans, not Elapsed,
  // and the figure over the bar is the one total.
  const ticks = [0, 0.25, 0.5, 0.75];
  return (
    <div className="mt-3" role="img" aria-label={t('dashboard.timing.strip')}>
      <div className="relative">
        <div
          className="relative h-1.5 w-full overflow-hidden rounded-full bg-surface-hover"
          onMouseMove={(event) => {
            const rect = event.currentTarget.getBoundingClientRect();
            if (rect.width <= 0) return;
            const index = bandAt(model.bands, ((event.clientX - rect.left) / rect.width) * 100);
            setTip(index);
            onHover(model.bands[index].kind);
          }}
          onMouseLeave={() => {
            setTip(null);
            onHover(null);
          }}
        >
          {dense ? (
            <>
              <div className="absolute inset-0" style={{ background: base }} />
              {hovered ? (
                <div
                  className="absolute inset-0"
                  style={{ background: stripGradient(model.bands, hovered) }}
                />
              ) : null}
            </>
          ) : (
            model.bands.map((item, index) => (
              <div
                key={index}
                className={`absolute inset-y-0 ${TIMING_SWATCH[item.kind].bg} ${
                  hovered && hovered !== item.kind ? 'opacity-25' : ''
                }`}
                style={{ left: `${item.leftPct}%`, width: `${item.widthPct}%` }}
              />
            ))
          )}
        </div>
        {band ? (
          <div
            className="pointer-events-none absolute -top-7 z-10 -translate-x-1/2 whitespace-nowrap rounded border border-border bg-surface-raised px-1.5 py-0.5 text-[12px] text-foreground shadow-card"
            style={{ left: `${Math.max(10, Math.min(band.leftPct + band.widthPct / 2, 90))}%` }}
          >
            {words}
          </div>
        ) : null}
      </div>
      <div className="relative mt-0.5 h-4 text-[12px] text-muted">
        {ticks.map((frac) => (
          <span
            key={frac}
            className="absolute -translate-x-1/2 whitespace-nowrap first:translate-x-0"
            style={{ left: `${frac * 100}%` }}
          >
            {frac === 0 ? '0' : formatDuration(model.total * frac)}
          </span>
        ))}
      </div>
    </div>
  );
}
