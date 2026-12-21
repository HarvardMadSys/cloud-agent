'use client';

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';

import {
  getAgentJobUsage,
  type AgentJobUsageApi,
  type AgentUsageTotalsApi,
} from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { AgentJob } from '../types';
import { isActiveJobState } from '../conversationJob';
import { usageSourceKey } from '../composer/providedModels';
import { reportedInput } from './reportedInput';
import {
  isOlderUsage,
  onAgentRecordsChanged,
  PUSH_FALLBACK_POLL_MS,
  useAgentPushLive,
} from '../agentPush';

const POLL_INTERVAL_MS = 15_000;
const MAX_RETRY_INTERVAL_MS = 60_000;

interface LoadedUsage {
  jobId: string;
  data: AgentJobUsageApi | null;
  loading: boolean;
  failed: boolean;
}

type DisplayTotals = AgentUsageTotalsApi;

function known(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

function count(value: number): string {
  return value.toLocaleString('en-US');
}

function runtimeTotals(runtime: AgentJobUsageApi['runtime'] | undefined): DisplayTotals | null {
  if (!runtime) return null;
  const input = reportedInput(runtime);
  return {
    calls: null,
    // Input tokens with the cache, as every screen counts them; none without.
    tokens_in: input?.withCache ? input.tokens : null,
    tokens_out: runtime.output_tokens,
    cache_read: runtime.cache_read_tokens,
    cache_write: runtime.cache_write_tokens ?? null,
    reasoning: runtime.reasoning_tokens ?? null,
    // Agents report no cost: the owner's provider bills the turn.
    spent_usd: null,
  };
}

function UsageSummary({
  totals,
  label,
  className,
}: {
  totals: DisplayTotals;
  label: string;
  className?: string;
}) {
  const t = useT();
  // Each count's words hold the count, so a language puts it where it reads.
  const values: Array<{ value: number; key: TranslationKey; tip?: TranslationKey }> = [];
  if (known(totals.calls)) {
    values.push({
      value: totals.calls,
      key:
        totals.calls === 1
          ? 'conversationPage.modelCalls.one'
          : 'conversationPage.modelCalls.other',
    });
  }
  if (known(totals.tokens_in))
    values.push({
      value: totals.tokens_in,
      key: 'conversationPage.inputTokens',
      tip: 'metric.inputTokensCount',
    });
  if (known(totals.tokens_out))
    values.push({ value: totals.tokens_out, key: 'conversationPage.outputTokens' });
  if (values.length === 0) return null;
  return (
    <p aria-label={label} className={className}>
      {values.map((item, index) => (
        <span key={item.key}>
          {index > 0 ? ' · ' : ''}
          <span title={t(item.tip ?? item.key, { count: count(item.value) })}>
            {t(item.key, { count: formatTokens(item.value) })}
          </span>
        </span>
      ))}
    </p>
  );
}

// Owned by the job view (`RunUsageProvider`), independently of which message
// or tab shows it.
export function useLedgerUsage(job: AgentJob): LoadedUsage | null {
  const [loaded, setLoaded] = useState<LoadedUsage | null>(null);
  const latest = useRef<Pick<LoadedUsage, 'jobId' | 'data'> | null>(null);
  // While the owner's change stream flows, the clock below is only a backstop.
  const pushLive = useAgentPushLive();

  useEffect(() => {
    let failures = 0;
    const active = isActiveJobState(job.state);
    const pollMs = pushLive ? PUSH_FALLBACK_POLL_MS : POLL_INTERVAL_MS;

    function show(data: AgentJobUsageApi | null) {
      const cached = latest.current?.jobId === job.id ? latest.current.data : null;
      // A late read must not replace a newer snapshot.
      const kept = data && cached && isOlderUsage(data, cached) ? cached : (data ?? cached);
      latest.current = { jobId: job.id, data: kept };
      setLoaded({ jobId: job.id, data: kept, loading: false, failed: false });
    }

    // One read at a time, and none while the page is hidden. A running turn
    // is read again on the clock; a settled one when a push asks.
    const poll = pollWhileVisible(async (signal) => {
      setLoaded((previous) => ({
        jobId: job.id,
        data: previous?.jobId === job.id ? previous.data : null,
        loading: previous?.jobId !== job.id || previous.loading,
        failed: previous?.jobId === job.id && previous.failed,
      }));
      try {
        const response = await getAgentJobUsage(job.id, signal);
        if (signal.aborted) return null;
        failures = 0;
        show(response);
        return response && active ? pollMs : null;
      } catch {
        if (signal.aborted) return null;
        setLoaded((previous) => ({
          jobId: job.id,
          data: previous?.jobId === job.id ? previous.data : null,
          loading: false,
          failed: true,
        }));
        // Network errors may clear without user action. Retry reads with a
        // capped rate while the job is displayed, including for completed runs.
        failures = Math.min(failures + 1, 3);
        return Math.min(POLL_INTERVAL_MS * 2 ** (failures - 1), MAX_RETRY_INTERVAL_MS);
      }
    });
    const unsubscribe = onAgentRecordsChanged((change) => {
      // A changed job (it may have ended) is read whole: its usage depends on it.
      const reread = change.resync || change.jobs.some((pushed) => pushed.id === job.id);
      const pushed = change.usageValues[job.id];
      if (pushed && !reread) show(pushed);
      else if (reread || change.usage.includes(job.id)) poll.now();
    });
    return () => {
      unsubscribe();
      poll();
    };
  }, [job.id, job.state, pushLive]);

  // Effects run after render; never expose the previous job in that first frame.
  return loaded?.jobId === job.id ? loaded : null;
}

const USAGE_CLASS = 'text-xs leading-5 text-gray-500 dark:text-gray-400';

/**
 * The shown turn's usage (the latest run's), read once for the page (`useLedgerUsage`): Chat's
 * note under the turn's reply and the Context tab's token line both show it.
 */
const RunUsage = createContext<LoadedUsage | null>(null);

export function RunUsageProvider({ job, children }: { job: AgentJob; children: ReactNode }) {
  const usage = useLedgerUsage(job);
  return <RunUsage.Provider value={usage}>{children}</RunUsage.Provider>;
}

export function useRunUsage(): LoadedUsage | null {
  return useContext(RunUsage);
}

/**
 * Chat's line under the shown turn's reply, while the shown attempt is the
 * current one: that a turn on a provided model ran on this deployment's key,
 * or nothing. The turn's tokens are in the Context tab (`LedgerUsage`), not
 * under every answer.
 */
export function useUsageNote(shown: boolean): ReactNode {
  const usage = useRunUsage();
  return shown && usageSourceKey(usage?.data) ? <UsageSourceNote usage={usage} /> : undefined;
}

function UsageSourceNote({ usage }: { usage: LoadedUsage | null }) {
  const t = useT();
  const sourceKey = usageSourceKey(usage?.data);
  return (
    <section aria-label={t('conversationPage.usage')} className={USAGE_CLASS}>
      {sourceKey ? t(sourceKey) : null}
    </section>
  );
}

/**
 * The runtime's counters for one turn, and, for a turn on a provided model,
 * that this deployment ran it. With `turnNo` it starts with the run it counts,
 * as the Context tab shows it beside the whole conversation's totals.
 */
export function LedgerUsage({ usage, turnNo }: { usage: LoadedUsage | null; turnNo?: number }) {
  const t = useT();
  const totals = runtimeTotals(usage?.data?.runtime);
  const hasValues = totals && (known(totals.tokens_in) || known(totals.tokens_out));
  const sourceKey = usageSourceKey(usage?.data);
  if (!hasValues && !sourceKey) return null;
  return (
    <section
      aria-label={t('conversationPage.usage')}
      className={`flex flex-wrap items-baseline gap-x-2 gap-y-1 ${USAGE_CLASS}`}
    >
      {turnNo !== undefined ? (
        <span className="font-medium text-gray-700 dark:text-gray-300">
          {t('runDetails.usageTitle', { number: turnNo })}
        </span>
      ) : null}
      {totals && hasValues ? (
        <>
          <UsageSummary totals={totals} label={t('conversationPage.runUsage')} />
          <span title={t('conversationPage.reportedByAgentTitle')}>
            {t('conversationPage.reportedByAgent')}
          </span>
        </>
      ) : null}
      {sourceKey ? <span>{t(sourceKey)}</span> : null}
    </section>
  );
}
