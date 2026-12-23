'use client';

// What the whole conversation says beyond the request shown above it: how many requests, the
// largest one, the compactions and the pace of growth. While a run is live it also names the size
// of the latest request reported: a finished request's, since no CLI here reports how full its
// window is right now.

import { useLocale } from '@/components/providers';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import type { ContextPointApi, ThreadContextApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import { CardInfo } from './CardInfo';
import { mergeCompactions } from './contextEventsPresent';
import { signedTokens } from './contextPresent';
import { recentGrowth, type Growth } from './dashboard/insights';
import { requestSize } from './requestSize';

type SizedPoint = Pick<ContextPointApi, 'prompt_tokens' | 'turn_no'>;

/** How many compactions the conversation had, as its events list counts them, and the last one. */
function compactionsOf(view: ThreadContextApi): { count: number; lastTurn: number | null } {
  const merged = mergeCompactions(view.events, view.compactions);
  const last = merged.items
    .filter(({ event }) => event.kind === 'compaction' && !event.superseded)
    .at(-1);
  return {
    count: Math.max(view.event_counts.compaction, merged.compactions),
    lastTurn: last?.event.turn_no ?? null,
  };
}

function roomNote(growth: Growth | null, compactedAfter: boolean, t: Translator): string {
  if (compactedAfter) return t('context.growth.compacted');
  if (!growth) return t('context.growth.tooFew');
  if (growth.room === null) return t('context.growth.over', { count: growth.requests });
  return t(growth.room === 1 ? 'context.growth.roomOne' : 'context.growth.room', {
    count: growth.room,
  });
}

export function ContextOverview({ view }: { view: ThreadContextApi }) {
  const { t, locale } = useLocale();
  // With nothing observed, a count of requests is unknown, not 0.
  const observed = view.coverage.attempts_observed > 0;
  const subagent = view.coverage.subagent_requests;
  const run = (point: SizedPoint) => t('context.peakDetail', { turn: point.turn_no });
  // Requests were made, and none of them had its size reported.
  const unsized = view.coverage.main_requests > 0 ? t('context.sizeNotReported') : '—';
  const live = view.latest?.turn_active ? view.latest : null;
  const compactions = compactionsOf(view);
  const compactedAfter = view.latest?.compacted_after === true;
  const growth = compactedAfter ? null : recentGrowth(view.requests);
  return (
    <div data-context-section="" className="border-t border-border pt-4">
      <StatStrip label={t('context.overview')}>
        <Stat
          label={t('context.requests')}
          value={observed ? view.coverage.main_requests.toLocaleString(locale) : '—'}
          note={
            observed && subagent > 0
              ? t('context.requestsDetail', { count: subagent.toLocaleString(locale) })
              : undefined
          }
        />
        <Stat
          label={t('context.peak')}
          value={view.peak ? requestSize(view.peak.prompt_tokens, t) : unsized}
          note={view.peak ? run(view.peak) : undefined}
          words={!view.peak && view.coverage.main_requests > 0}
        />
        <Stat
          label={t('context.compactions')}
          value={observed ? compactions.count.toLocaleString(locale) : '—'}
          note={
            compactions.lastTurn === null
              ? undefined
              : t('context.compactionsLast', { turn: compactions.lastTurn })
          }
        />
        <Stat
          label={<GrowthLabel noted={view.requests.length > 0} />}
          value={growth ? signedTokens(Math.round(growth.perRequest), formatTokens) : '—'}
          unit={growth ? t('context.growth.unit') : undefined}
          note={roomNote(growth, compactedAfter, t)}
        />
      </StatStrip>
      {live ? <LiveLine point={live.point} /> : null}
    </div>
  );
}

function GrowthLabel({ noted }: { noted: boolean }) {
  const { t } = useLocale();
  const title = t('context.growth');
  if (!noted) return title;
  return (
    <span className="flex items-center gap-1">
      {title}
      <span className="-my-2">
        <CardInfo card={title} notes={[{ text: t('context.growth.note') }]} />
      </span>
    </span>
  );
}

/** That more is coming, and the last size there is. */
function LiveLine({ point }: { point: ContextPointApi }) {
  const { t } = useLocale();
  return (
    <div className="mt-3 flex flex-wrap items-baseline gap-x-5 gap-y-1 text-[13px] text-secondary">
      <p role="status">{t('context.turnActive')}</p>
      <p className="tabular-nums">
        <span>{t('context.latestRequest')}</span>{' '}
        <span className="font-medium text-foreground">{requestSize(point.prompt_tokens, t)}</span>
        {` · ${t('context.peakDetail', { turn: point.turn_no })}`}
      </p>
    </div>
  );
}
