'use client';

import '@/lib/i18n/dictionaries/metrics';
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';

import type { AgentJobUsageApi } from '@/lib/api/agents';
import { formatTokens } from '@/lib/metricFormat';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import type { AgentJob } from '../types';
import { useJobUsageReads } from '../AgentReadProvider';
import { isActiveJobState } from '../conversationJob';
import { restLeft } from '../taskOpening';
import { usageSourceKey } from '@/components/features/agents/models/providedModels';
import { counted, reportedInput } from './reportedInput';
import {
  isAgentPushLive,
  isOlderUsage,
  onAgentPushLiveChanged,
  onAgentRecordsChanged,
  PUSH_FALLBACK_POLL_MS,
} from '../pushedRecords';

const POLL_INTERVAL_MS = 15_000;
const MAX_RETRY_INTERVAL_MS = 60_000;

interface LoadedUsage {
  jobId: string;
  data: AgentJobUsageApi | null;
  loading: boolean;
  failed: boolean;
}

function UsageSummary({ input, output }: { input: number | null; output: number | null }) {
  const t = useT();
  return (
    <p aria-label={t('conversationPage.runUsage')}>
      {input === null ? null : (
        <span title={t('metric.inputTokensCount', { count: input.toLocaleString('en-US') })}>
          {t('conversationPage.inputTokens', { count: formatTokens(input) })}
        </span>
      )}
      {input === null || output === null ? null : ' · '}
      {output === null ? null : (
        <span title={t('conversationPage.outputTokens', { count: output.toLocaleString('en-US') })}>
          {t('conversationPage.outputTokens', { count: formatTokens(output) })}
        </span>
      )}
    </p>
  );
}

// Owned by the job view (`RunUsageProvider`), independently of which message or tab shows it. The
// run panel reads the same usage (`jobUsageReads.ts`): what either reads or is pushed, both show.
export function useLedgerUsage(job: AgentJob): LoadedUsage | null {
  const usageReads = useJobUsageReads();
  const [loaded, setLoaded] = useState<LoadedUsage | null>(null);
  const latest = useRef<Pick<LoadedUsage, 'jobId' | 'data'> | null>(null);

  useEffect(() => {
    let failures = 0;
    const active = isActiveJobState(job.state);
    // While the owner's change stream flows, the clock below is only a backstop.
    const pollMs = () => (isAgentPushLive() ? PUSH_FALLBACK_POLL_MS : POLL_INTERVAL_MS);

    function show(data: AgentJobUsageApi | null) {
      const cached = latest.current?.jobId === job.id ? latest.current.data : null;
      // A late read must not replace a newer snapshot.
      const kept = data && cached && isOlderUsage(data, cached) ? cached : (data ?? cached);
      latest.current = { jobId: job.id, data: kept };
      setLoaded({ jobId: job.id, data: kept, loading: false, failed: false });
    }

    // A running turn is read again on the clock; a settled one when a push asks.
    const poll = pollWhileVisible(async (signal) => {
      setLoaded((previous) => ({
        jobId: job.id,
        data: previous?.jobId === job.id ? previous.data : null,
        loading: previous?.jobId !== job.id || previous.loading,
        failed: previous?.jobId === job.id && previous.failed,
      }));
      try {
        const response = await usageReads.read(job.id, signal);
        if (signal.aborted) return null;
        failures = 0;
        show(response);
        return response && active ? pollMs() : null;
      } catch {
        if (signal.aborted) return null;
        setLoaded((previous) => ({
          jobId: job.id,
          data: previous?.jobId === job.id ? previous.data : null,
          loading: false,
          failed: true,
        }));
        // Retry reads with a capped rate, for completed runs too.
        failures = Math.min(failures + 1, 3);
        return Math.min(POLL_INTERVAL_MS * 2 ** (failures - 1), MAX_RETRY_INTERVAL_MS);
      }
    }, restLeft());
    const unwatch = usageReads.watch(job.id, show);
    const unsubscribe = onAgentRecordsChanged((change) => {
      // A changed job may have ended: its usage is read again.
      const reread = change.resync || change.jobs.some((pushed) => pushed.id === job.id);
      const pushed = change.usageValues[job.id];
      if (pushed && !reread) show(usageReads.keep(job.id, pushed));
      else if (reread || change.usage.includes(job.id)) poll.now();
    });
    // Read again at once as the stream goes down. As it comes up, it says itself what to read.
    const unfollow = onAgentPushLiveChanged(() => {
      if (!isAgentPushLive()) poll.now();
    });
    return () => {
      unwatch();
      unsubscribe();
      unfollow();
      poll();
    };
  }, [job.id, job.state, usageReads]);

  // Effects run after render; never expose the previous job in that first frame.
  return loaded?.jobId === job.id ? loaded : null;
}

const USAGE_CLASS = 'text-xs leading-5 text-muted';

/** The shown turn's usage, read once for the page (`useLedgerUsage`). */
const RunUsage = createContext<LoadedUsage | null>(null);

export function RunUsageProvider({ job, children }: { job: AgentJob; children: ReactNode }) {
  const usage = useLedgerUsage(job);
  return <RunUsage.Provider value={usage}>{children}</RunUsage.Provider>;
}

export function useRunUsage(): LoadedUsage | null {
  return useContext(RunUsage);
}

/** That a turn on a provided model ran on this deployment's key, or nothing. */
export function useUsageNote(shown: boolean): ReactNode {
  const usage = useRunUsage();
  const t = useT();
  const sourceKey = shown ? usageSourceKey(usage?.data) : null;
  return sourceKey ? (
    <section aria-label={t('conversationPage.usage')} className={USAGE_CLASS}>
      {t(sourceKey)}
    </section>
  ) : undefined;
}

/** A run's reported token counts, as the Context tab shows them beside the whole conversation's. */
export function LedgerUsage({ usage, turnNo }: { usage: LoadedUsage | null; turnNo?: number }) {
  const t = useT();
  const runtime = usage?.data?.runtime;
  const reported = reportedInput(runtime);
  const input = reported?.withCache ? reported.tokens : null;
  const output = counted(runtime?.output_tokens) ? runtime.output_tokens : null;
  const hasValues = input !== null || output !== null;
  const sourceKey = usageSourceKey(usage?.data);
  if (!hasValues && !sourceKey) return null;
  const title =
    turnNo === undefined
      ? t('conversationPage.runUsage')
      : t('runDetails.usageTitle', { number: turnNo });
  return (
    <section
      aria-label={t('conversationPage.usage')}
      className={`flex flex-wrap items-center gap-x-2 gap-y-1 ${USAGE_CLASS}`}
    >
      <span className="flex items-center gap-1 font-medium text-secondary">
        {title}
        {hasValues ? (
          <About name={title}>
            <p>{t('conversationPage.reportedByAgentTitle')}</p>
          </About>
        ) : null}
      </span>
      {hasValues ? <UsageSummary input={input} output={output} /> : null}
      {sourceKey ? <span>{t(sourceKey)}</span> : null}
    </section>
  );
}
