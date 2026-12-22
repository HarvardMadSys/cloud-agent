'use client';

import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import {
  getOwnerResources,
  getOwnerTokens,
  type OwnerResourceHistory,
  type OwnerTokenUsage,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import { UsageChart } from './UsageChart';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { FOOTNOTE, LoadError, RangeNote, StatStrip, Tile, errorKey } from './UsageParts';
import {
  cachedShare,
  chartDays,
  compactCount,
  coreHours,
  decimal,
  duration,
  formatShare,
  gibHours,
  partlyMeasured,
  reasoningPartly,
  tokenTotal,
  utcMidnightLocal,
} from './usagePresent';

const DURATION_UNIT: Record<'hours' | 'minutes', TranslationKey> = {
  hours: 'settings.usage.hours',
  minutes: 'settings.usage.minutes',
};

/** Both halves of the range's history; each one fails on its own. */
function useHistory(range: UsageRangePreset, attempt: number) {
  const [tokens, setTokens] = useState<OwnerTokenUsage | null>(null);
  const [resources, setResources] = useState<OwnerResourceHistory | null>(null);
  const [tokenError, setTokenError] = useState<TranslationKey | null>(null);
  const [resourceError, setResourceError] = useState<TranslationKey | null>(null);
  const [loading, setLoading] = useState(true);

  // Not `t`: a change of language re-renders the history from what it holds.
  // Reading it again sent both requests a second time and cleared an error.
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setTokenError(null);
    setResourceError(null);
    // Model usage can be refused while container history still reads.
    const failed =
      (clear: () => void, report: (error: TranslationKey) => void) => (cause: unknown) => {
        if (controller.signal.aborted) return;
        clear();
        report(errorKey(cause));
      };
    const reads = [
      getOwnerTokens(range, controller.signal).then(
        setTokens,
        failed(() => setTokens(null), setTokenError),
      ),
      getOwnerResources(range, controller.signal).then(
        setResources,
        failed(() => setResources(null), setResourceError),
      ),
    ];
    void Promise.all(reads).then(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [range, attempt]);
  return { tokens, resources, tokenError, resourceError, loading };
}

/**
 * The range's model usage and container use, with the chart and the model
 * table. `action` is the range control and `description` says what else it
 * applies to.
 */
export function UsageHistory({
  range,
  action,
  description,
}: {
  range: UsageRangePreset;
  action?: React.ReactNode;
  description?: React.ReactNode;
}) {
  const { t } = useLocale();
  const [attempt, setAttempt] = useState(0);
  const { tokens, resources, tokenError, resourceError, loading } = useHistory(range, attempt);
  const retry = () => setAttempt((value) => value + 1);
  const period = tokens?.period ?? resources?.period ?? null;
  const totals = resources?.totals;
  const hours = (seconds: number) => {
    const { unit, value } = duration(seconds);
    return t(DURATION_UNIT[unit], { value });
  };
  return (
    <SettingsSection
      id="settings-usage-history"
      title={t('settings.usage.history')}
      description={description}
      action={action}
    >
      <SettingsGroup>
        {tokenError ? <LoadError error={tokenError} onRetry={retry} /> : null}
        {resourceError ? <LoadError error={resourceError} onRetry={retry} /> : null}
        <HistoryTiles tokens={tokens} resources={resources} loading={loading} />
        {tokens || resources ? (
          <UsageChart
            days={chartDays(tokens?.days, resources?.days)}
            bucket={period?.bucket ?? 'day'}
          />
        ) : null}
        {tokens ? <UsageByModel usage={tokens} /> : null}
      </SettingsGroup>
      <div className="mt-3 space-y-1">
        <RangeNote period={period} />
        {totals && partlyMeasured(totals) ? (
          <p className={FOOTNOTE}>
            {t('settings.usage.partlyMeasured', {
              measured: hours(totals.measured_seconds),
              running: hours(totals.running_seconds),
            })}
          </p>
        ) : null}
        <DayNote generatedAt={resources?.generated_at ?? tokens?.generated_at} />
      </div>
    </SettingsSection>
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
  const hours = (seconds: number) => {
    const { unit, value } = duration(seconds);
    return t(DURATION_UNIT[unit], { value });
  };
  let tokenDetail: string | undefined;
  if (summary?.totals) {
    tokenDetail = t('settings.usage.tokensInOut', {
      in: compactCount(summary.totals.tokens_in),
      out: compactCount(summary.totals.tokens_out),
    });
  }
  const dash = (value: string | null) => value ?? '—';
  return (
    <StatStrip busy={loading}>
      {/* What each agent reported: its provider keeps the bill and the limits. */}
      <Tile
        label={t('settings.usage.cost')}
        value={t('settings.usage.costProvider')}
        detail={t('settings.usage.costProviderDetail')}
        words
      />
      <Tile
        label={t('settings.usage.tokens')}
        value={dash(summary ? compactCount(tokenTotal(summary)) : null)}
        detail={tokenDetail ?? t('settings.usage.tokensReported')}
      />
      <CacheTile usage={summary} />
      <ReasoningTile usage={summary} />
      <Tile
        label={t('settings.usage.runningTime')}
        value={dash(totals ? hours(totals.running_seconds) : null)}
      />
      <Tile
        label={t('settings.usage.cpuTime')}
        value={dash(
          totals ? t('settings.usage.coreHours', { value: decimal(coreHours(totals)) }) : null,
        )}
      />
      <Tile
        label={t('settings.usage.memoryTime')}
        value={dash(
          totals ? t('settings.usage.gbHours', { value: decimal(gibHours(totals)) }) : null,
        )}
      />
    </StatStrip>
  );
}

/** When a UTC day starts in the reader's own time, and where the numbers come from. */
function DayNote({ generatedAt }: { generatedAt: string | undefined }) {
  const { t, locale } = useLocale();
  // Only after a history loads: the server's render has no reader time zone,
  // and the first browser render has to match it.
  const dayStart = generatedAt ? utcMidnightLocal(Date.parse(generatedAt), locale) : null;
  return (
    <>
      <p className={FOOTNOTE}>
        {dayStart
          ? t('settings.usage.utcNoteLocal', { time: dayStart })
          : t('settings.usage.utcNote')}
      </p>
      <p className={FOOTNOTE}>{t('settings.usage.reportedNote')}</p>
    </>
  );
}

/** How much of the input was read from the cache; a dash unless both sides are fully known. */
function CacheTile({ usage }: { usage: AdminUsageAggregate | undefined }) {
  const { t } = useLocale();
  const share = usage ? cachedShare(usage) : null;
  let detail: string | undefined;
  if (share !== null && usage?.totals) {
    detail = t('settings.usage.cacheReadOf', {
      read: compactCount(usage.totals.cache_read),
      in: compactCount(usage.totals.tokens_in),
    });
  }
  return (
    <Tile label={t('settings.usage.cacheHitRate')} value={formatShare(share)} detail={detail} />
  );
}

/**
 * Reasoning tokens. They are a part of output tokens, so the token total holds
 * them already; they are shown on their own and never added to it again.
 */
function ReasoningTile({ usage }: { usage: AdminUsageAggregate | undefined }) {
  const { t } = useLocale();
  const partly = usage ? reasoningPartly(usage) : false;
  const reported = usage?.totals?.reasoning != null;
  return (
    <Tile
      label={t('settings.usage.reasoning')}
      value={compactCount(usage?.totals?.reasoning)}
      detail={t(
        !reported
          ? 'settings.usage.reasoningNotReported'
          : partly
            ? 'settings.usage.reasoningPartly'
            : 'settings.usage.reasoningInOutput',
      )}
    />
  );
}

function UsageByModel({ usage }: { usage: OwnerTokenUsage }) {
  const { t } = useLocale();
  const rows = [...usage.by_model.groups, ...(usage.by_model.other ? [usage.by_model.other] : [])];
  if (rows.length === 0) {
    return <SettingsRow description={t('settings.usage.noData')} />;
  }
  const other = usage.by_model.other;
  return (
    <div className="overflow-x-auto bg-surface pb-1.5">
      <table className="w-full min-w-[28rem] text-left text-sm leading-5">
        <caption className="px-4 pb-1 pt-4 text-left text-sm font-medium leading-5 text-foreground">
          {t('settings.usage.byModel')}
        </caption>
        <thead className="text-[13px] text-secondary">
          <tr>
            <th scope="col" className="py-1.5 pl-4 pr-3 font-normal">
              {t('settings.usage.model')}
            </th>
            <th
              scope="col"
              className="py-1.5 pr-3 text-right font-normal"
              title={t('metric.inputTokens')}
            >
              {t('settings.usage.tokensIn')}
            </th>
            <th scope="col" className="py-1.5 pr-3 text-right font-normal">
              {t('settings.usage.tokensOut')}
            </th>
            <th scope="col" className="py-1.5 pr-4 text-right font-normal">
              {t('settings.usage.turnsColumn')}
            </th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((group) => (
            <tr
              key={group === other ? '\u0000other' : (group.key ?? '\u0000unknown')}
              className="border-t border-border/60"
            >
              <th
                scope="row"
                className={`max-w-[16rem] truncate py-2 pl-4 pr-3 font-normal text-foreground ${
                  group !== other && group.key ? 'font-mono text-[13px]' : ''
                }`}
              >
                {group === other
                  ? t('settings.usage.otherModels')
                  : (group.key ?? t('settings.usage.unknownModel'))}
              </th>
              <td className="py-2 pr-3 text-right">
                {compactCount(group.usage.totals?.tokens_in)}
              </td>
              <td className="py-2 pr-3 text-right">
                {compactCount(group.usage.totals?.tokens_out)}
              </td>
              <td className="py-2 pr-4 text-right">
                {group.usage.run_count.toLocaleString('en-US')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
