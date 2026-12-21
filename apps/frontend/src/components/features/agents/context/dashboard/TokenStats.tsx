'use client';

// Token Stats: the conversation's tokens as a ring. Layout adapted from
// bowenliang123/dsh-context `src/client/components/statsTokens.tsx`
// (Apache-2.0, commit 32982aa6aa2c70fbda6b81281de98a72ea625001). Its accounting
// is not: dsh-context scales estimated categories to the billed input
// (`anchoredParts`), which here would invent system-prompt and schema sizes.
// So the ring shows one basis at a time and never mixes their denominators:
//
// - Reported (exact, the default): the tokens the agents reported for every
//   turn, input split by cache, and output, summed. These are the
//   conversation's totals (`GET …/thread/stats`, see `useThreadStats`), from
//   the same per-turn rollups as each turn's usage line, so a one-turn
//   conversation shows the same numbers here and there. The cache hit and the
//   output speed beside the ring are theirs too. Until they are read the card
//   says so, and a failed read says it failed, not that nothing was recorded.
// - Estimated content: each stored item once, by category, priced from its
//   characters; the system prompt and tool schemas every request carries are
//   listed as not recorded, with no arc, until the request meter measured them.
//
// A count an agent did not report is never drawn as 0: the ring leaves it out
// and the legend says it was not reported.

import { useState } from 'react';
import { useLocale } from '@/components/providers';
import type { AgentThreadStatsApi, SessionTokensApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatTokenEstimate, formatTokens } from '@/lib/metricFormat';
import type { ThreadStatsStatus } from '../../conversation/useThreadStats';
import { DashCard, Toggle, shareText } from './DashCard';
import { Donut, type DonutSegment } from './Donut';
import { SliceList, type SliceRow } from './SliceList';
import { PALETTE, labelOf, swatchOf } from './palette';

type Basis = 'recorded' | 'provider';

type Part = readonly [key: string, label: TranslationKey, bg: string, stroke: string];

const SPLIT_PARTS: readonly Part[] = [
  ['uncached', 'dashboard.tokens.uncached', 'bg-sky-500', 'stroke-sky-500'],
  ['cache_read', 'dashboard.tokens.cacheRead', 'bg-teal-500', 'stroke-teal-500'],
  ['cache_write', 'dashboard.tokens.cacheWrite', 'bg-amber-500', 'stroke-amber-500'],
  ['output', 'dashboard.tokens.output', 'bg-pink-500', 'stroke-pink-500'],
];
/** When the agent's counters cannot be split by cache (an unverified agent). */
const RAW_PARTS: readonly Part[] = [
  ['input', 'dashboard.tokens.input', 'bg-sky-500', 'stroke-sky-500'],
  ['output', 'dashboard.tokens.output', 'bg-pink-500', 'stroke-pink-500'],
];
/** What each reported part counts, as every screen defines it. */
const PART_TIP: Record<string, TranslationKey> = {
  uncached: 'metric.uncachedInput',
  cache_read: 'metric.cacheRead',
  cache_write: 'metric.cacheWrite',
  input: 'metric.inputRaw',
};

interface RingView {
  segments: DonutSegment[];
  rows: SliceRow[];
  center: string;
  sub: string;
  note: string;
}

/**
 * The reported counts the ring draws, by part; null for a part not reported.
 * Null as a whole when the conversation's agents reported no counts at all.
 */
export function reportedValues(
  stats: AgentThreadStatsApi,
): { parts: readonly Part[]; values: Record<string, number | null> } | null {
  if (stats.tokens_source !== 'runtime') return null;
  const uncached = stats.uncached_input_tokens;
  const read = stats.cache_read_tokens;
  if (uncached !== null && read !== null) {
    // Cache reads and writes are parts of the input; the rest was not cached.
    // A cache write nobody reported counts as none, as the server's split took it.
    const values = {
      uncached,
      cache_read: read,
      cache_write: stats.cache_write_tokens ?? 0,
      output: stats.output_tokens,
    };
    return { parts: SPLIT_PARTS, values };
  }
  return { parts: RAW_PARTS, values: { input: stats.input_tokens, output: stats.output_tokens } };
}

function reportedView(stats: AgentThreadStatsApi | null, t: Translator): RingView {
  const sub = t('dashboard.tokens.providerSub');
  const reported = stats ? reportedValues(stats) : null;
  if (!stats || !reported) {
    // A harness that reports no counts says so once a turn ran; before, nothing did.
    const none = stats && stats.turns > 0 ? 'dashboard.tokens.unreported' : 'dashboard.tokens.none';
    return { segments: [], rows: [], center: '—', sub, note: t(none) };
  }
  const { parts, values } = reported;
  const total = parts.reduce((sum, [key]) => sum + (values[key] ?? 0), 0);
  return {
    segments: parts.map(([key, , , stroke]) => ({ key, stroke, value: values[key] ?? 0 })),
    rows: parts.map(([key, label, bg]) => {
      const value = values[key];
      const tip = PART_TIP[key];
      const row = { key, bg, label: t(label), ...(tip ? { tip: t(tip) } : {}) };
      // Not reported is said in words, dimmed and without a share; never drawn as 0.
      if (value === null) {
        return { ...row, count: t('dashboard.tokens.notReported'), pct: null, dim: true };
      }
      return { ...row, count: formatTokens(value), pct: shareText(value, total) };
    }),
    center: total > 0 ? formatTokens(total) : '—',
    sub,
    note: t(
      stats.turns === 1
        ? 'dashboard.tokens.providerNote.one'
        : 'dashboard.tokens.providerNote.other',
      { count: stats.turns },
    ),
  };
}

function recordedView(tokens: SessionTokensApi, t: Translator, locale: string): RingView {
  const total = tokens.recorded_total;
  return {
    segments: tokens.recorded.map((share) => ({
      key: share.key,
      stroke: swatchOf(share.key).stroke,
      value: share.tokens,
    })),
    rows: [
      ...tokens.not_recorded.map((key) => ({
        key,
        bg: PALETTE[key]?.bg ?? PALETTE.other.bg,
        label: t(labelOf(key)),
        count: t('dashboard.notRecorded'),
        pct: null,
        tip: t('dashboard.notRecordedTip'),
        dim: true,
      })),
      ...tokens.recorded.map((share) => ({
        key: share.key,
        bg: swatchOf(share.key).bg,
        label: t(labelOf(share.key)),
        count: formatTokenEstimate(share.tokens),
        pct: shareText(share.tokens, total),
        tip: t('dashboard.tokens.items', { count: share.items.toLocaleString(locale) }),
      })),
    ],
    center: formatTokenEstimate(total),
    sub: t('dashboard.tokens.recordedSub'),
    note: t('dashboard.tokens.recordedNote', {
      read: tokens.turns_read.toLocaleString(locale),
      turns: tokens.turns.toLocaleString(locale),
    }),
  };
}

/** The cache hit and output speed beside the ring, from the reported totals. */
function ReportedRates({ stats }: { stats: AgentThreadStatsApi | null }) {
  const { t } = useLocale();
  const hit = stats?.cache_hit_ratio;
  const rate = stats?.output_tokens_per_second;
  return (
    <>
      {typeof hit === 'number' ? (
        <span className="text-[12px] text-muted" title={t('dashboard.tokens.cacheHitTip')}>
          {t('dashboard.tokens.cacheHit', { pct: `${Math.round(hit * 100)}%` })}
        </span>
      ) : null}
      {typeof rate === 'number' ? (
        <span className="text-[12px] text-muted" title={t('dashboard.tokens.speedTip')}>
          {t('dashboard.tokens.speed', { rate: Math.round(rate) })}
        </span>
      ) : null}
    </>
  );
}

export function TokenStats({
  tokens,
  stats,
  status = 'ready',
}: {
  tokens: SessionTokensApi | null;
  /** The conversation's reported totals; null until read. */
  stats: AgentThreadStatsApi | null;
  /** Whether `stats` has been read; while it has not, null means nothing yet. */
  status?: ThreadStatsStatus;
}) {
  const { t, locale } = useLocale();
  const [basis, setBasis] = useState<Basis>('provider');
  const [hover, setHover] = useState<string | null>(null);
  const aside = (
    <div className="flex flex-wrap items-center gap-2">
      <ReportedRates stats={stats} />
      <Toggle
        label={t('dashboard.tokens.basis')}
        value={basis}
        onChange={setBasis}
        options={[
          {
            value: 'provider',
            label: t('dashboard.tokens.provider'),
            tip: t('dashboard.tokens.providerTip'),
          },
          {
            value: 'recorded',
            label: t('dashboard.tokens.recorded'),
            tip: t('dashboard.tokens.recordedTip'),
          },
        ]}
      />
    </div>
  );
  // The reported totals not read yet, or not read at all: never "nothing recorded".
  const unread = basis === 'provider' && status !== 'ready';
  if ((basis === 'recorded' && !tokens) || unread) {
    let words: TranslationKey = 'dashboard.tokens.none';
    if (unread) words = status === 'loading' ? 'context.loading' : 'dashboard.tokens.failed';
    return (
      <DashCard title={t('dashboard.tokens.title')} aside={aside}>
        <p className="text-xs text-muted">{t(words)}</p>
      </DashCard>
    );
  }
  const view =
    basis === 'recorded' && tokens ? recordedView(tokens, t, locale) : reportedView(stats, t);
  const empty = view.segments.every((segment) => segment.value <= 0);
  return (
    <DashCard title={t('dashboard.tokens.title')} aside={aside}>
      <div className="flex flex-wrap items-center gap-3">
        <Donut
          segments={view.segments}
          centerTop={empty ? '—' : view.center}
          centerSub={view.sub}
          hoverKey={hover}
          onHoverKey={setHover}
        />
        <SliceList
          rows={view.rows}
          hoverKey={hover}
          onHoverKey={setHover}
          label={t('dashboard.tokens.title')}
        />
      </div>
      <p className="mt-2 text-[12px] text-muted">{view.note}</p>
      {basis === 'recorded' && tokens?.truncated ? (
        <p className="text-[12px] text-muted">{t('dashboard.tokens.truncated')}</p>
      ) : null}
    </DashCard>
  );
}
