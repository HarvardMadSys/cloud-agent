'use client';

import { createTarget } from '@/lib/temporaryWorkspace';
import { useEffect, useRef, useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { failure, say, type Message } from '@/lib/i18n/translate';

import { createAgentJob, type AgentJobApi, type AgentJobUsageApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { areWhole } from '@/lib/trajectory/trajectory';
import { useJobUsageReads } from '../AgentReadProvider';

import { TabPanel } from './StepDetailParts';
import { useGoToTask } from '../taskMove';
import { untilNamed } from '../taskOpening';
import type { AgentJob } from '../types';
import { onAgentRecordsChanged } from '../agentPush';
import { runFacts } from './runFacts';
import { RunMeasurementsTab } from './RunMeasurementsTab';
import { RunOverviewTab } from './RunOverviewTab';
import { RunRawTab } from './RunRawTab';
import { RunUsageTab } from './RunUsageTab';

import type { RunTab } from './trajectoryInspectorTabs';

function useJobUsage(jobId: string): {
  usage: AgentJobUsageApi | null;
  loaded: boolean;
  error: string | null;
} {
  const t = useT();
  const usageReads = useJobUsageReads();
  const cached = usageReads.kept(jobId);
  const [usage, setUsage] = useState<AgentJobUsageApi | null>(cached ?? null);
  const [loaded, setLoaded] = useState(cached !== undefined);
  // Translated as it is returned, so a change of language neither aborts nor repeats a read.
  const [error, setError] = useState<Message | null>(null);
  const [read, setRead] = useState(0);
  const requested = useRef(false);
  const currentJob = useRef(jobId);

  // A scope replaced by a sign-out or an account switch aborts this read and re-reads inside the
  // owner's own scope. What the conversation's own read finds is shown here too.
  useEffect(() => {
    if (currentJob.current !== jobId) {
      currentJob.current = jobId;
      requested.current = false;
    }
    const known = usageReads.kept(jobId);
    const mustRead = requested.current || known === undefined;
    requested.current = false;
    setUsage(known ?? null);
    setLoaded(known !== undefined);
    const unwatch = usageReads.watch(jobId, (kept) => {
      setUsage(kept);
      setError(null);
      setLoaded(true);
    });
    if (!mustRead) return unwatch;
    const controller = new AbortController();
    usageReads
      .read(jobId, controller.signal)
      .then((kept) => {
        if (controller.signal.aborted) return;
        setUsage(kept);
        setError(null);
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(failure(cause, 'runDetails.loadUsageFailed'));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoaded(true);
      });
    return () => {
      unwatch();
      controller.abort();
    };
  }, [jobId, read, usageReads]);

  // A pushed change to this job's usage is shown as sent, or read at once when it came without a
  // value.
  useEffect(
    () =>
      onAgentRecordsChanged((change) => {
        const pushed = change.usageValues[jobId];
        if (pushed && !change.resync) {
          setUsage(usageReads.keep(jobId, pushed));
          setError(null);
          setLoaded(true);
        } else if (change.resync || change.usage.includes(jobId)) {
          requested.current = true;
          setRead((value) => value + 1);
        }
      }),
    [jobId, usageReads],
  );

  return { usage, loaded, error: error ? say(t, error) : null };
}

/** The attempt a host is running now, or null. A turn that waits to run again has none. */
function runningAttempt(
  record: AgentJobApi | null | undefined,
  loaded: AgentJob | null,
): number | null {
  const [state, attemptId] = record
    ? [record.state, record.current_attempt_id]
    : [loaded?.state, loaded?.currentAttemptId];
  return state === 'running' ? (attemptId ?? null) : null;
}

export function RunDetails({
  jobId,
  turnNo,
  tab,
  job,
  fallback,
  attempts,
  loading = false,
  failed = false,
  onSelectTab,
  onOpenGitDiff,
}: {
  jobId: string;
  turnNo: number;
  tab: RunTab;
  job?: AgentJobApi | null;
  /** The turn the page has loaded, which may be another one. */
  fallback?: AgentJob | null;
  /** The turn's attempts, as far as the page has read them. */
  attempts: readonly AttemptLog[];
  loading?: boolean;
  /** The page's last read of them failed: some may be missing. */
  failed?: boolean;
  onSelectTab: (tab: RunTab) => void;
  onOpenGitDiff: () => void;
}) {
  const t = useT();
  const unread = { loading, failed: failed || !areWhole(attempts) };
  const goToTask = useGoToTask();
  const account = useSignedInAccount();
  const idPrefix = `run-${jobId}`;
  const { usage, loaded, error } = useJobUsage(jobId);
  const [restarting, setRestarting] = useState(false);
  // A Message, so it is said in the language on screen, not the one it was set in.
  const [restartError, setRestartError] = useState<Message | null>(null);

  // The loaded conversation can describe a different turn, and must never supply that turn's status
  // or metadata.
  const loadedTurn = fallback?.id === jobId ? fallback : null;
  const facts = runFacts(job, loadedTurn, t);
  const { turnFallback, repo, prompt, model } = facts;

  async function restartInNewSession() {
    if (restarting || !repo || !prompt || !model) return;
    setRestarting(true);
    setRestartError(null);
    try {
      const restart = await createAgentJob(
        {
          ...createTarget(repo),
          task_prompt: prompt,
          model,
          ...((job?.reasoning_effort ?? turnFallback?.reasoningEffort)
            ? { reasoning_effort: job?.reasoning_effort ?? turnFallback?.reasoningEffort }
            : {}),
        },
        { account },
      );
      goToTask({
        jobId: restart.id,
        threadId: restart.thread_id,
        title: untilNamed(restart, prompt),
        repo: restart.repo,
      });
    } catch (cause: unknown) {
      setRestarting(false);
      setRestartError(failure(cause, 'runDetails.restartFailed'));
    }
  }

  if (tab === 'usage') {
    return (
      <TabPanel idPrefix={idPrefix} tab="usage">
        <RunUsageTab turnNo={turnNo} usage={usage} loaded={loaded} error={error} />
      </TabPanel>
    );
  }

  if (tab === 'measurements') {
    return (
      <TabPanel idPrefix={idPrefix} tab="measurements">
        <RunMeasurementsTab
          // Another run's figures are another read.
          key={jobId}
          runningAttemptId={runningAttempt(job, loadedTurn)}
          {...{ turnNo, jobId, job, attempts, ...unread }}
        />
      </TabPanel>
    );
  }

  if (tab === 'raw') {
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        <RunRawTab {...{ turnNo, attempts, ...unread }} />
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="overview">
      <RunOverviewTab
        turnNo={turnNo}
        job={job}
        attempts={attempts}
        facts={facts}
        restarting={restarting}
        restartError={restartError}
        onRestart={restartInNewSession}
        onOpenMeasurements={() => onSelectTab('measurements')}
        onOpenGitDiff={onOpenGitDiff}
      />
    </TabPanel>
  );
}
