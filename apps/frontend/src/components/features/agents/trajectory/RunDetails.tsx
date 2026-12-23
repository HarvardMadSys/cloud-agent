'use client';

import { apiRepo } from '@/lib/temporaryWorkspace';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { failure, say, type Message } from '@/lib/i18n/translate';

import {
  createAgentJob,
  getAgentJobUsage,
  type AgentJobApi,
  type AgentJobUsageApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { StoredEvent } from './trajectorySteps';
import { useAgentReads } from '../AgentReadProvider';

import { useAttemptNumbers } from '../job-detail/attemptNumbers';
import { TabPanel } from './StepDetailParts';
import { useGoToTask } from '../taskMove';
import { untilNamed } from '../taskOpening';
import type { AgentJob } from '../types';
import { isOlderUsage, onAgentRecordsChanged } from '../agentPush';
import { runFacts } from './runFacts';
import { RunMeasurementsTab } from './RunMeasurementsTab';
import { RunOverviewTab } from './RunOverviewTab';
import { RunRawTab } from './RunRawTab';
import { RunUsageTab } from './RunUsageTab';

import type { RunTab } from './trajectoryInspectorTabs';

/**
 * Cache `next` for a job unless what is cached is newer, and return what is kept: a read and a
 * push can arrive in any order. Snapshots live in the signed-in owner's read scope, so no usage is
 * kept across owners.
 */
function rememberUsage(
  reads: AgentReadScope,
  jobId: string,
  next: AgentJobUsageApi | null,
): AgentJobUsageApi | null {
  const known = reads.getUsage(jobId);
  const kept = next && known && isOlderUsage(next, known) ? known : next;
  reads.setUsage(jobId, kept);
  return kept;
}

function useJobUsage(jobId: string): {
  usage: AgentJobUsageApi | null;
  loaded: boolean;
  error: string | null;
} {
  const t = useT();
  const reads = useAgentReads();
  const cached = reads.getUsage(jobId);
  const [usage, setUsage] = useState<AgentJobUsageApi | null>(cached ?? null);
  const [loaded, setLoaded] = useState(cached !== undefined);
  // Translated as it is returned, so a change of language neither aborts nor repeats a read.
  const [error, setError] = useState<Message | null>(null);
  const [read, setRead] = useState(0);
  const requested = useRef(false);
  const currentJob = useRef(jobId);
  // The scope this render joined; an answer that outlives it is dropped.
  const readsRef = useRef(reads);
  readsRef.current = reads;
  // Raised by each usage pushed for this job without a version: a read that left before it is taken
  // to be older, and is dropped.
  const pushes = useRef(0);

  // A scope replaced by a sign-out or an account switch aborts this read and re-reads inside the
  // owner's own scope.
  useEffect(() => {
    if (currentJob.current !== jobId) {
      currentJob.current = jobId;
      requested.current = false;
    }
    const known = reads.getUsage(jobId);
    const mustRead = requested.current || known === undefined;
    requested.current = false;
    setUsage(known ?? null);
    setLoaded(known !== undefined);
    if (!mustRead) return undefined;
    const controller = new AbortController();
    const pushesBefore = pushes.current;
    getAgentJobUsage(jobId, controller.signal)
      .then((read) => {
        if (controller.signal.aborted || pushes.current !== pushesBefore) return;
        // A usage pushed while this read was on its way may be the newer one.
        setUsage(rememberUsage(reads, jobId, read));
        setError(null);
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted && pushes.current === pushesBefore) {
          setError(failure(cause, 'runDetails.loadUsageFailed'));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoaded(true);
      });
    return () => controller.abort();
  }, [jobId, read, reads]);

  // A pushed change to this job's usage is shown as sent, or read at once when it came without a
  // value.
  useEffect(
    () =>
      onAgentRecordsChanged((change) => {
        const pushed = change.usageValues[jobId];
        if (pushed && !change.resync) {
          if (!pushed.version) pushes.current += 1;
          // A read that left after this was computed may already show more.
          setUsage(rememberUsage(reads, jobId, pushed));
          setError(null);
          setLoaded(true);
        } else if (change.resync || change.usage.includes(jobId)) {
          requested.current = true;
          setRead((value) => value + 1);
        }
      }),
    [jobId, reads],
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
          repo: apiRepo(repo),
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
