'use client';

import { createTarget } from '@/lib/temporaryWorkspace';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { failure, say, type Message } from '@/lib/i18n/translate';

import {
  createAgentJob,
  type AgentJobApi,
  type AgentJobUsageApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import type { StoredEvent } from './trajectorySteps';
import { useJobUsageReads } from '../AgentReadProvider';

import { useAttemptNumbers } from '../job-detail/attemptNumbers';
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

/**
 * The number each of a turn's attempts has within the turn, by its id, as far as the page knows
 * it. The turn's own record and the attempts' timing (`timed`) number the attempts they list; the
 * turn the page has loaded fills in what those leave out. A number they give one attempt is never
 * given to another.
 */
export function turnAttemptNumbers(
  record: AgentJobApi | null | undefined,
  loaded: AgentJob | null | undefined,
  timed: ReadonlyMap<number, number> = new Map(),
): Map<number, number> {
  const numbers = new Map(timed);
  for (const attempt of record?.attempt_telemetry ?? []) {
    numbers.set(attempt.attempt_id, attempt.attempt_no);
  }
  const recorded = new Set(numbers.values());
  for (const attempt of loaded?.attempts ?? []) {
    if (attempt.id === undefined || numbers.has(attempt.id) || recorded.has(attempt.no)) continue;
    numbers.set(attempt.id, attempt.no);
  }
  return numbers;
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
  events,
  eventsLoading = false,
  eventsFailed = false,
  onSelectTab,
  onOpenGitDiff,
}: {
  jobId: string;
  turnNo: number;
  tab: RunTab;
  job?: AgentJobApi | null;
  /** The turn the page has loaded, which may be another one. */
  fallback?: AgentJob | null;
  events: StoredEvent[];
  /** The page is still reading the conversation's events. */
  eventsLoading?: boolean;
  /** The page's last read of them failed: some may be missing. */
  eventsFailed?: boolean;
  onSelectTab: (tab: RunTab) => void;
  onOpenGitDiff: () => void;
}) {
  const t = useT();
  const goToTask = useGoToTask();
  const account = useSignedInAccount();
  const idPrefix = `run-${jobId}`;
  const { usage, loaded, error } = useJobUsage(jobId);
  const [restarting, setRestarting] = useState(false);
  // A Message, so it is said in the language on screen, not the one it was set in.
  const [restartError, setRestartError] = useState<Message | null>(null);

  const runEvents = useMemo(
    () => (events as AgentThreadEventApi[]).filter((event) => event.job_id === jobId),
    [events, jobId],
  );
  const attempts = useMemo(() => {
    const grouped = new Map<number, AgentThreadEventApi[]>();
    for (const event of runEvents) {
      const group = grouped.get(event.attempt_id);
      if (group) group.push(event);
      else grouped.set(event.attempt_id, [event]);
    }
    return [...grouped.entries()].sort(([a], [b]) => a - b);
  }, [runEvents]);

  // The loaded conversation can describe a different turn, and must never supply that turn's status
  // or metadata.
  const loadedTurn = fallback?.id === jobId ? fallback : null;
  const facts = runFacts(job, loadedTurn, t);
  const { turnFallback, repo, prompt, model } = facts;
  const timed = useAttemptNumbers().get(jobId);
  const attemptNumbers = turnAttemptNumbers(job, loadedTurn, timed);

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
          {...{ turnNo, jobId, job, attempts, attemptNumbers, eventsLoading, eventsFailed }}
        />
      </TabPanel>
    );
  }

  if (tab === 'raw') {
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        <RunRawTab
          turnNo={turnNo}
          runEvents={runEvents}
          attempts={attempts}
          attemptNumbers={attemptNumbers}
        />
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="overview">
      <RunOverviewTab
        turnNo={turnNo}
        job={job}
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
