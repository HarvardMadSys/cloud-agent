'use client';

import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { OwnerResourceHistory, OwnerTokenUsage, UsageRangePreset } from '@/lib/api/ownerUsage';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import { UsageChart } from './UsageChart';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import { usageResources, usageTokens } from './usageReads';
import { ByModelOutline } from './UsageOutlines';
import { FOOTNOTE, LoadError, RangeNote, errorKey } from './UsageParts';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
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

/**
 * Both halves of the range's history; each one fails on its own. A range read before shows its last
 * answers while it is read again. `settled` once both have answered or failed for the first time.
 */
function useHistory(range: UsageRangePreset, attempt: number) {
  const account = useSignedInAccount();
  const [tokens, setTokens] = useState(() => usageTokens.last(account, range));
  const [resources, setResources] = useState(() => usageResources.last(account, range));
  const [tokenError, setTokenError] = useState<TranslationKey | null>(null);
  const [resourceError, setResourceError] = useState<TranslationKey | null>(null);
  const [loading, setLoading] = useState(tokens === null || resources === null);
  const [settled, setSettled] = useState(!loading);

  useEffect(() => {
    let current = true;
    const lastTokens = usageTokens.last(account, range);
    const lastResources = usageResources.last(account, range);
    if (lastTokens && lastResources) {
      setTokens(lastTokens);
      setResources(lastResources);
      setLoading(false);
    } else setLoading(true);
    setTokenError(null);
    setResourceError(null);
    // Model usage can be refused while container history still reads.
    const failed =
      (clear: () => void, report: (error: TranslationKey) => void) => (cause: unknown) => {
        if (!current) return;
        clear();
        report(errorKey(cause));
      };
    const reads = [
      usageTokens.read(account, range).then(
        (answer) => current && setTokens(answer),
        failed(() => setTokens(null), setTokenError),
      ),
      usageResources.read(account, range).then(
        (answer) => current && setResources(answer),
        failed(() => setResources(null), setResourceError),
      ),
    ];
    void Promise.all(reads).then(() => {
      if (!current) return;
      setLoading(false);
      setSettled(true);
    });
    return () => {
      current = false;
    };
  }, [account, range, attempt]);
  return { tokens, resources, tokenError, resourceError, loading, settled };
}

export function UsageHistory({
  range,
  action,
  description,
  onRead,
}: {
  range: UsageRangePreset;
  action?: React.ReactNode;
  description?: React.ReactNode;
  /** Called once both halves of the first range have answered or failed. */
  onRead?: () => void;
}) {
  const { t } = useLocale();
  const [attempt, setAttempt] = useState(0);
  const { tokens, resources, tokenError, resourceError, loading, settled } = useHistory(
    range,
    attempt,
  );
  useEffect(() => {
    if (settled) onRead?.();
  }, [settled, onRead]);
  const retry = () => setAttempt((value) => value + 1);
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
      {settled ? <HistoryNotes tokens={tokens} resources={resources} /> : null}
    </SettingsSection>
  );
}

function HistoryNotes({
  tokens,
  resources,
}: {
  tokens: OwnerTokenUsage | null;
  resources: OwnerResourceHistory | null;
}) {
  const { t } = useLocale();
  const totals = resources?.totals;
  const hours = (seconds: number) => {
    const { unit, value } = duration(seconds);
    return `${value} ${t(DURATION_UNIT[unit])}`;
  };
  return (
    <div className="mt-3 space-y-1">
      <RangeNote period={tokens?.period ?? resources?.period} />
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
  let tokenDetail: string | undefined;
  if (summary?.totals) {
    tokenDetail = t('settings.usage.tokensInOut', {
      in: compactCount(summary.totals.tokens_in),
      out: compactCount(summary.totals.tokens_out),
    });
  }
  const dash = (value: string | null) => value ?? '—';
  return (
    <StatStrip framed busy={loading}>
      {/* What each agent reported: its provider keeps the bill and the limits. */}
      <Stat
        label={t('settings.usage.cost')}
        value={t('settings.usage.costProvider')}
        note={t('settings.usage.costProviderDetail')}
        words
      />
      <Stat
        label={t('settings.usage.tokens')}
        value={dash(summary ? compactCount(tokenTotal(summary)) : null)}
        note={tokenDetail ?? t('settings.usage.tokensReported')}
      />
      <CacheTile usage={summary} waiting={loading && !summary} />
      <ReasoningTile usage={summary} />
      <Stat
        label={t('settings.usage.runningTime')}
        value={dash(running ? running.value : null)}
        unit={running ? t(DURATION_UNIT[running.unit]) : undefined}
      />
      <Stat
        label={t('settings.usage.cpuTime')}
        value={dash(totals ? decimal(coreHours(totals)) : null)}
        unit={totals ? t('settings.usage.coreHours') : undefined}
      />
      <Stat
        label={t('settings.usage.memoryTime')}
        value={dash(totals ? decimal(gibHours(totals)) : null)}
        unit={totals ? t('settings.usage.gbHours') : undefined}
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

/**
 * How much of the input was read from the cache; a dash unless both sides are fully known. While
 * `waiting`, its line is there with dashes, so the row has its height.
 */
function CacheTile({
  usage,
  waiting,
}: {
  usage: AdminUsageAggregate | undefined;
  waiting: boolean;
}) {
  const { t } = useLocale();
  const share = usage ? cachedShare(usage) : null;
  let detail = waiting ? t('settings.usage.cacheReadOf', { read: '—', in: '—' }) : undefined;
  if (share !== null && usage?.totals) {
    detail = t('settings.usage.cacheReadOf', {
      read: compactCount(usage.totals.cache_read),
      in: compactCount(usage.totals.tokens_in),
    });
  }
  return <Stat label={t('settings.usage.cacheHitRate')} value={formatShare(share)} note={detail} />;
}

/** Reasoning tokens are part of output tokens, so they are never added to the total. */
function ReasoningTile({ usage }: { usage: AdminUsageAggregate | undefined }) {
  const { t } = useLocale();
  const partly = usage ? reasoningPartly(usage) : false;
  const reported = usage?.totals?.reasoning != null;
  return (
    <Stat
      label={t('settings.usage.reasoning')}
      value={compactCount(usage?.totals?.reasoning)}
      note={t(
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
    <TableScroll localized label={t('settings.usage.byModel')} className="bg-surface pb-1.5">
      <table className={`${DATA_TABLE} min-w-[28rem]`}>
        <caption className="px-4 pb-1 pt-4 text-left text-sm font-medium leading-5 text-foreground">
          <span className="sticky left-4">{t('settings.usage.byModel')}</span>
        </caption>
        <thead>
          <tr>
            <th scope="col" className={`${DATA_TH} pl-4`}>
              {t('settings.usage.model')}
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC}`} title={t('metric.inputTokens')}>
              {t('settings.usage.tokensIn')}
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
              {t('settings.usage.tokensOut')}
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC} pr-4`}>
              {t('settings.usage.turnsColumn')}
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
                {group === other
                  ? t('settings.usage.otherModels')
                  : (group.key ?? t('settings.usage.unknownModel'))}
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
