'use client';

// The conversation's tokens as a share bar. Layout adapted from bowenliang123/dsh-context
// `src/client/components/statsTokens.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). The bar shows one basis at a time and never mixes
// their denominators: the tokens the agents reported (exact), or each recorded item once, priced
// from its characters (estimate). A count an agent did not report is never drawn as 0.

import { useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { AgentThreadStatsApi, RecordedContentApi } from '@/lib/api/agents';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import type { ThreadStatsStatus } from '../../conversation/useThreadStats';
import type { CardNote } from '../CardInfo';
import { useLateContent } from '../lateContent';
import { DashCard, shareText } from './DashCard';
import type { BarPart } from './PartsBar';
import { ShareBar } from './ShareBar';
import { SliceList, type SliceRow } from './SliceList';
import { BILLING_SWATCH } from '@/design/colors/context';
import { labelOf, swatchOf } from './palette';

type Basis = 'recorded' | 'provider';

type Part = readonly [key: string, label: TranslationKey, bg: string];

const SPLIT_PARTS: readonly Part[] = [
  ['uncached', 'dashboard.tokens.uncached', BILLING_SWATCH.uncached.bg],
  ['cache_read', 'dashboard.tokens.cacheRead', BILLING_SWATCH.cache_read.bg],
  ['cache_write', 'dashboard.tokens.cacheWrite', BILLING_SWATCH.cache_write.bg],
  ['output', 'dashboard.tokens.output', BILLING_SWATCH.output.bg],
];
/** When the agent's counters cannot be split by cache (an unverified agent). */
const RAW_PARTS: readonly Part[] = [
  ['input', 'dashboard.tokens.input', BILLING_SWATCH.uncached.bg],
  ['output', 'dashboard.tokens.output', BILLING_SWATCH.output.bg],
];
const PART_TIP: Record<string, TranslationKey> = {
  uncached: 'metric.uncachedInput',
  cache_read: 'metric.cacheRead',
  cache_write: 'metric.cacheWrite',
  input: 'metric.inputRaw',
};

interface ShareView {
  segments: BarPart[];
  rows: SliceRow[];
  center: string;
  sub: string;
  note: string;
}

/**
 * The reported counts the bar draws, null for a part not reported; null as a whole when the agents
 * reported no counts at all.
 */
export function reportedValues(
  stats: AgentThreadStatsApi,
): { parts: readonly Part[]; values: Record<string, number | null> } | null {
  const { uncached_input_tokens: uncached, cache_read_tokens: read, output_tokens: output } = stats;
  if (uncached !== null && read !== null) {
    // A cache write nobody reported counts as none, as in the server's split.
    const values = {
      uncached,
      cache_read: read,
      cache_write: stats.cache_write_tokens ?? 0,
      output,
    };
    return { parts: SPLIT_PARTS, values };
  }
  const input = stats.input_tokens;
  return input === null && output === null ? null : { parts: RAW_PARTS, values: { input, output } };
}

function reportedView(stats: AgentThreadStatsApi | null, t: Translator): ShareView {
  const reported = stats ? reportedValues(stats) : null;
  const sub = t('dashboard.tokens.providerSub');
  if (!stats || !reported) {
    // A harness that reports no counts says so once a turn ran.
    const none = stats && stats.turns > 0 ? 'dashboard.tokens.unreported' : 'dashboard.tokens.none';
    return { segments: [], rows: [], center: '—', sub, note: t(none) };
  }
  const { parts, values } = reported;
  const total = parts.reduce((sum, [key]) => sum + (values[key] ?? 0), 0);
  return {
    segments: parts.map(([key, , bg]) => ({ key, bg, value: values[key] ?? 0 })),
    rows: parts.map(([key, label, bg]) => {
      const value = values[key];
      const tip = PART_TIP[key];
      return {
        key,
        bg,
        label: t(label),
        tip: tip && t(tip),
        count: value === null ? t('dashboard.tokens.notReported') : formatTokens(value),
        pct: value === null ? null : shareText(value, total),
      };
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

function recordedView(recorded: RecordedContentApi, t: Translator, locale: string): ShareView {
  const total = recorded.total_tokens;
  const { turns } = recorded;
  return {
    segments: recorded.shares.map((share) => ({
      key: share.key,
      bg: swatchOf(share.key).bg,
      value: share.tokens,
    })),
    rows: [
      ...recorded.not_recorded.map((key) => ({
        key,
        bg: swatchOf(key).bg,
        label: t(labelOf(key)),
        count: t('dashboard.notRecorded'),
        pct: null,
        tip: t('dashboard.notRecordedTip'),
      })),
      ...recorded.shares.map((share) => ({
        key: share.key,
        bg: swatchOf(share.key).bg,
        label: t(labelOf(share.key)),
        count: formatTokens(share.tokens),
        pct: shareText(share.tokens, total),
        tip: t('dashboard.tokens.items', { count: share.items.toLocaleString(locale) }),
      })),
    ],
    center: formatTokens(total),
    sub: t('dashboard.tokens.recordedSub'),
    note: [
      t(turns === 1 ? 'dashboard.tokens.runs.one' : 'dashboard.tokens.runs.other', {
        count: turns.toLocaleString(locale),
      }),
      ...(recorded.truncated ? [t('dashboard.tokens.low')] : []),
    ].join(' · '),
  };
}

function ReportedRates({ stats }: { stats: AgentThreadStatsApi | null }) {
  const { t } = useLocale();
  const hit = stats?.cache_hit_ratio;
  const rate = stats?.output_tokens_per_second;
  const lateHit = useLateContent<HTMLSpanElement>(typeof hit === 'number');
  const lateRate = useLateContent<HTMLSpanElement>(typeof rate === 'number');
  if (typeof hit !== 'number' && typeof rate !== 'number') return null;
  return (
    <p className="flex flex-wrap gap-x-4 text-[13px] text-secondary">
      {typeof hit === 'number' ? (
        <span ref={lateHit} className="tabular-nums" title={t('dashboard.tokens.cacheHitTip')}>
          {t('dashboard.tokens.cacheHit', { pct: shareText(hit, 1) })}
        </span>
      ) : null}
      {typeof rate === 'number' ? (
        <span ref={lateRate} className="tabular-nums" title={t('dashboard.tokens.speedTip')}>
          {t('dashboard.tokens.speed', { rate: Math.round(rate) })}
        </span>
      ) : null}
    </p>
  );
}

function tokenNotes(
  recorded: RecordedContentApi,
  stats: AgentThreadStatsApi | null,
  t: Translator,
): CardNote[] {
  const parts = (stats && reportedValues(stats)?.parts) ?? SPLIT_PARTS;
  const notes: CardNote[] = [
    { term: t('dashboard.tokens.provider'), text: t('dashboard.tokens.providerTip') },
    ...parts
      .filter(([key]) => PART_TIP[key])
      .map(([key, label]) => ({ term: t(label), text: t(PART_TIP[key]) })),
    { text: t('dashboard.tokens.cacheHitTip') },
    { text: t('dashboard.tokens.speedTip') },
    {
      term: t('dashboard.tokens.recorded'),
      text: `${t('dashboard.tokens.recordedTip')} ${t('dashboard.tokens.recordedNote')}`,
    },
  ];
  if (recorded.truncated) notes.push({ text: t('dashboard.tokens.truncated') });
  if (recorded.not_recorded.length > 0) {
    notes.push({ term: t('dashboard.notRecorded'), text: t('dashboard.notRecordedTip') });
  }
  return notes;
}

export function TokenStats({
  recorded,
  stats,
  status,
  footer,
}: {
  recorded: RecordedContentApi;
  stats: AgentThreadStatsApi | null;
  status: ThreadStatsStatus;
  /** The latest run's own count, under the conversation's. */
  footer?: ReactNode;
}) {
  const { t, locale } = useLocale();
  const [basis, setBasis] = useState<Basis>('provider');
  const [hover, setHover] = useState<string | null>(null);
  const notes = tokenNotes(recorded, stats, t);
  const late = useLateContent<HTMLDivElement>(status === 'ready');
  const aside = (
    <SegmentedControl
      kind="pressed"
      size="sm"
      className="-my-1"
      label={t('dashboard.tokens.basis')}
      value={basis}
      onChange={setBasis}
      items={[
        {
          value: 'provider',
          label: t('dashboard.tokens.provider'),
          term: true,
          title: t('dashboard.tokens.providerTip'),
        },
        {
          value: 'recorded',
          label: t('dashboard.tokens.recorded'),
          term: true,
          title: t('dashboard.tokens.recordedTip'),
        },
      ]}
    />
  );
  // Not read yet, or not at all: never "nothing recorded".
  if (basis === 'provider' && status !== 'ready') {
    return (
      <DashCard title={t('dashboard.tokens.title')} notes={notes} aside={aside}>
        <div className="flex flex-wrap items-baseline justify-between gap-x-5">
          <p className="text-[13px] text-secondary">
            {t(status === 'loading' ? 'context.loading' : 'dashboard.tokens.failed')}
          </p>
          <ReportedRates stats={stats} />
        </div>
        {footer}
      </DashCard>
    );
  }
  const view = basis === 'recorded' ? recordedView(recorded, t, locale) : reportedView(stats, t);
  const empty = view.segments.every((segment) => segment.value <= 0);
  return (
    <DashCard title={t('dashboard.tokens.title')} notes={notes} aside={aside}>
      {/* The estimate does not wait for the totals: it is on screen when they come. */}
      <div ref={basis === 'provider' ? late : undefined}>
        <ShareBar
          segments={view.segments}
          total={empty ? '—' : view.center}
          sub={view.sub}
          aside={<ReportedRates stats={stats} />}
          hoverKey={hover}
          onHoverKey={setHover}
        />
        <SliceList
          rows={view.rows}
          hoverKey={hover}
          onHoverKey={setHover}
          label={t('dashboard.tokens.title')}
        />
        <p className="mt-3 text-[12px] leading-5 tabular-nums text-secondary">{view.note}</p>
      </div>
      {footer}
    </DashCard>
  );
}
