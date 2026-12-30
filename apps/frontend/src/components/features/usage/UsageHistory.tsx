'use client';

import '@/lib/i18n/dictionaries/metrics';
import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useRead } from '@/components/providers/useRead';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { OwnerResourceHistory, OwnerTokenUsage, UsageRangePreset } from '@/lib/api/ownerUsage';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import { UsageChart } from './UsageChart';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/ui/SettingsRows';
import { usageResources, usageTokens } from './usageReads';
import { ByModelOutline } from './UsageOutlines';
import { FOOTNOTE, LoadError, RangeSpan, errorKey } from './UsageParts';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { compactCount } from '@/lib/metricFormat';
import {
  cachedShare,
  chartDays,
  coreHours,
  decimal,
  duration,
  formatShare,
  gibHours,
  partlyMeasured,
  reasoningPartly,
  tokenTotal,
  utcMidnightLocal,
} from '@/lib/api/usagePresent';

const DURATION_UNIT: Record<'hours' | 'minutes', TranslationKey> = {
  hours: 'usage.hours',
  minutes: 'usage.minutes',
};

/**
 * Both halves of the range's history; each one fails on its own. The halves of the range before
 * stay until both of the next have answered or failed, so that the two are always of one range.
 * `settled` once a range has got that far.
 */
function useHistory(range: UsageRangePreset) {
  const account = useSignedInAccount();
  const tokens = useRead(usageTokens, [range]);
  const resources = useRead(usageResources, [range]);
  const loading = tokens.loading || resources.loading;
  const now = { account, tokens: tokens.data, resources: resources.data };
  const [last, setLast] = useState(loading ? null : now);
  const before = last?.account === account ? last : null;
  if (!loading && (before?.tokens !== now.tokens || before.resources !== now.resources)) {
    setLast(now);
  }
  const retrying = tokens.refreshing || resources.refreshing;
  return {
    ...(loading && before ? before : now),
    tokenError: tokens.error === null ? null : errorKey(tokens.error),
    resourceError: resources.error === null ? null : errorKey(resources.error),
    reading: loading || retrying,
    settled: before !== null,
    retrying,
    // One outage fails both, and one press reads both again.
    retry: () => {
      for (const half of [tokens, resources]) if (half.error !== null) void half.refresh();
    },
  };
}

export function UsageHistory({
  range,
  action,
  onRead,
}: {
  range: UsageRangePreset;
  action?: React.ReactNode;
  /** Called once both halves of the first range have answered or failed. */
  onRead?: () => void;
}) {
  const { t } = useLocale();
  const { tokens, resources, tokenError, resourceError, reading, settled, retrying, retry } =
    useHistory(range);
  useEffect(() => {
    if (settled) onRead?.();
  }, [settled, onRead]);
  return (
    <SettingsSection
      id="usage-history"
      formerId="settings-usage-history"
      title={t('usage.history')}
      about={<HistoryAbout tokens={tokens} resources={resources} />}
      action={action}
    >
      <SettingsGroup>
        {tokenError ? <LoadError error={tokenError} busy={retrying} onRetry={retry} /> : null}
        {resourceError ? <LoadError error={resourceError} busy={retrying} onRetry={retry} /> : null}
        <HistoryTiles tokens={tokens} resources={resources} loading={reading} />
        {tokens || resources || !settled ? (
          <UsageChart
            days={settled ? chartDays(tokens?.days, resources?.days) : null}
            bucket={(tokens?.period ?? resources?.period)?.bucket ?? 'day'}
          />
        ) : null}
        {tokens ? <UsageByModel usage={tokens} /> : null}
        {settled || tokens || tokenError ? null : <ByModelOutline />}
      </SettingsGroup>
      {/* Under a table whose length is not known until then. */}
      {settled ? <PartlyMeasured totals={resources?.totals} /> : null}
    </SettingsSection>
  );
}

/** What the figures cover, and how they are counted. */
function HistoryAbout({
  tokens,
  resources,
}: {
  tokens: OwnerTokenUsage | null;
  resources: OwnerResourceHistory | null;
}) {
  const { t } = useLocale();
  return (
    <>
      <RangeSpan period={tokens?.period ?? resources?.period} />
      <p>{t('usage.range.scopeNote')}</p>
      <DayNote generatedAt={resources?.generated_at ?? tokens?.generated_at} />
      <p>{t('usage.reportedNote')}</p>
    </>
  );
}

/** How much of the running time CPU and memory cover, where that is not all of it. */
function PartlyMeasured({ totals }: { totals: OwnerResourceHistory['totals'] | undefined }) {
  const { t } = useLocale();
  if (!totals || !partlyMeasured(totals)) return null;
  const hours = (seconds: number) => {
    const { unit, value } = duration(seconds);
    return `${value} ${t(DURATION_UNIT[unit])}`;
  };
  return (
    <p className={`mt-3 ${FOOTNOTE}`}>
      {t('usage.partlyMeasured', {
        measured: hours(totals.measured_seconds),
        running: hours(totals.running_seconds),
      })}
    </p>
  );
}

function HistoryTiles({
  tokens,
  resources,
  loading,
}: {
  tokens: OwnerTokenUsage | null;
  resources: OwnerResourceHistory | null;
  loading: boolean;
}) {
  const { t } = useLocale();
  const totals = resources?.totals;
  const summary = tokens?.summary;
  const running = totals ? duration(totals.running_seconds) : null;
  // Always there, with dashes while there is nothing to say, so the row keeps its height.
  const tokenDetail = t('usage.tokensInOut', {
    in: summary?.totals ? compactCount(summary.totals.tokens_in) : '—',
    out: summary?.totals ? compactCount(summary.totals.tokens_out) : '—',
  });
  const dash = (value: string | null) => value ?? '—';
  return (
    <StatStrip framed busy={loading}>
      {/* What each agent reported: its provider keeps the bill and the limits. */}
      <Stat label={t('usage.cost')} value={t('usage.costProvider')} words />
      <Stat
        label={t('usage.tokens')}
        value={dash(summary ? compactCount(tokenTotal(summary)) : null)}
        note={tokenDetail}
      />
      <CacheTile usage={summary} />
      <ReasoningTile usage={summary} />
      <Stat
        label={t('usage.runningTime')}
        value={dash(running ? running.value : null)}
        unit={running ? t(DURATION_UNIT[running.unit]) : undefined}
      />
      <Stat
        label={t('usage.cpuTime')}
        value={dash(totals ? decimal(coreHours(totals)) : null)}
        unit={totals ? t('usage.coreHours') : undefined}
      />
      <Stat
        label={t('usage.memoryTime')}
        value={dash(totals ? decimal(gibHours(totals)) : null)}
        unit={totals ? t('usage.gbHours') : undefined}
      />
    </StatStrip>
  );
}

/** When a UTC day starts in the reader's own time, and what counts on it. */
function DayNote({ generatedAt }: { generatedAt: string | undefined }) {
  const { t, locale } = useLocale();
  // Only after a history loads: the server's render has no reader time zone,
  // and the first browser render has to match it.
  const dayStart = generatedAt ? utcMidnightLocal(Date.parse(generatedAt), locale) : null;
  return <p>{dayStart ? t('usage.utcNoteLocal', { time: dayStart }) : t('usage.utcNote')}</p>;
}

/**
 * How much of the input was read from the cache; a dash unless both sides are fully known. While
 * `waiting`, its line is there with dashes, so the row has its height.
 */
function CacheTile({ usage }: { usage: AdminUsageAggregate | undefined }) {
  const { t } = useLocale();
  const share = usage ? cachedShare(usage) : null;
  const known = share !== null && usage?.totals;
  const detail = t('usage.cacheReadOf', {
    read: known ? compactCount(known.cache_read) : '—',
    in: known ? compactCount(known.tokens_in) : '—',
  });
  return <Stat label={t('usage.cacheHitRate')} value={formatShare(share)} note={detail} />;
}

/** Reasoning tokens are part of output tokens, so they are never added to the total. */
function ReasoningTile({ usage }: { usage: AdminUsageAggregate | undefined }) {
  const { t } = useLocale();
  const partly = usage ? reasoningPartly(usage) : false;
  const reported = usage?.totals?.reasoning != null;
  let note: string | undefined;
  if (!reported) note = t('usage.reasoningNotReported');
  else if (partly) note = t('usage.reasoningPartly');
  return (
    <Stat label={t('usage.reasoning')} value={compactCount(usage?.totals?.reasoning)} note={note} />
  );
}

function UsageByModel({ usage }: { usage: OwnerTokenUsage }) {
  const { t } = useLocale();
  const rows = [...usage.by_model.groups, ...(usage.by_model.other ? [usage.by_model.other] : [])];
  if (rows.length === 0) {
    return <SettingsRow description={t('usage.noData')} />;
  }
  const other = usage.by_model.other;
  return (
    <TableScroll localized label={t('usage.byModel')} className="bg-surface pb-1.5">
      <table className={`${DATA_TABLE} min-w-[28rem]`}>
        <caption className="px-4 pb-1 pt-4 text-left text-sm font-medium leading-5 text-foreground">
          <span className="sticky left-4">{t('usage.byModel')}</span>
        </caption>
        <thead>
          <tr>
            <th scope="col" className={`${DATA_TH} pl-4`}>
              {t('usage.model')}
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC}`} title={t('metric.inputTokens')}>
              {t('usage.tokensIn')}
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
              {t('usage.tokensOut')}
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC} pr-4`}>
              {t('usage.turnsColumn')}
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((group) => (
            <tr
              key={group === other ? '\u0000other' : (group.key ?? '\u0000unknown')}
              className={DATA_ROW}
            >
              <th
                scope="row"
                className={`${DATA_TD} max-w-[16rem] truncate pl-4 font-normal text-foreground ${
                  group !== other && group.key ? 'font-mono text-[13px]' : ''
                }`}
              >
                {group === other ? t('usage.otherModels') : (group.key ?? t('usage.unknownModel'))}
              </th>
              <td className={`${DATA_TD} ${NUMERIC}`}>
                {compactCount(group.usage.totals?.tokens_in)}
              </td>
              <td className={`${DATA_TD} ${NUMERIC}`}>
                {compactCount(group.usage.totals?.tokens_out)}
              </td>
              <td className={`${DATA_TD} ${NUMERIC} pr-4`}>
                {group.usage.run_count.toLocaleString('en-US')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}
