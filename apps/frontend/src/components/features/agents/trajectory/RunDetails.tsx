'use client';

// Run details, scoped to one turn.
//
// The previous drawer described "the run" while the page could move on to a
// later turn, so its numbers silently changed meaning. This one is opened from
// a specific turn and reads that job only: its own status, its own attempts,
// its own ledger snapshot.

import { apiRepo } from '@/lib/temporaryWorkspace';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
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

import { TabPanel } from './StepDetailParts';
import type { AgentJob } from '../types';
import { isOlderUsage, onAgentRecordsChanged } from '../agentPush';
import { runFacts } from './runFacts';
import { AttemptTurnFooter } from '../conversation/AttemptTurnFooter';
import { RunOverviewTab } from './RunOverviewTab';
import { RunRawTab } from './RunRawTab';
import { RunUsageTab } from './RunUsageTab';

import type { RunTab } from './trajectoryInspectorTabs';

/**
 * Cache `next` for a job unless what is cached is newer, and return what is
 * kept. Every write goes through here: a read and a push can arrive in any
 * order, and their versions say which is newer.
 *
 * Snapshots live in the signed-in owner's read scope, so they are dropped when
 * that scope is replaced by a sign-out or an account switch; the panel keeps
 * no usage across owners.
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
  // Translated as it is returned, so the read below needs no `t`: a change of
  // language re-renders the panel and neither aborts nor repeats a read.
  const [error, setError] = useState<Message | null>(null);
  const [read, setRead] = useState(0);
  const requested = useRef(false);
  const currentJob = useRef(jobId);
  // The scope this render joined; an answer that outlives it is dropped.
  const readsRef = useRef(reads);
  readsRef.current = reads;
  // Raised by each usage pushed for this job without a version: a read that
  // left before it is taken to be older, and is dropped.
  const pushes = useRef(0);

  // A scope replaced by a sign-out or an account switch aborts this read and
  // re-reads inside the owner's own scope.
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

  // A pushed change to this job's usage is shown as sent, or read at once when
  // it came without a value: it is the server saying there is something new.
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
 * The number each of a turn's attempts has within the turn, by its id, as far
 * as the page knows it. Events name their attempt by its id, which counts
 * every attempt the service has run.
 *
 * The turn's record numbers the attempts it lists, as Overview shows them,
 * but only the turn's own read carries them: a row from the thread's read
 * lists none. The turn the page has loaded numbers the attempts its events
 * show, as the conversation does, and fills in what the record leaves out:
 * all of it while the turn's row is not in hand, or an attempt that started
 * after the row was read. A number the record gives one attempt is never
 * given to another.
 */
export function turnAttemptNumbers(
  record: AgentJobApi | null | undefined,
  loaded: AgentJob | null | undefined,
): Map<number, number> {
  const numbers = new Map(
    (record?.attempt_telemetry ?? []).map((attempt) => [attempt.attempt_id, attempt.attempt_no]),
  );
  const recorded = new Set(numbers.values());
  for (const attempt of loaded?.attempts ?? []) {
    if (attempt.id === undefined || numbers.has(attempt.id) || recorded.has(attempt.no)) continue;
    numbers.set(attempt.id, attempt.no);
  }
  return numbers;
}

export function RunDetails({
  jobId,
  turnNo,
  tab,
  job,
  fallback,
  events,
  onOpenGitDiff,
}: {
  jobId: string;
  turnNo: number;
  tab: RunTab;
  job?: AgentJobApi | null;
  /** The turn the page has loaded, which may be another one. */
  fallback?: AgentJob | null;
  events: StoredEvent[];
  onOpenGitDiff: () => void;
}) {
  const t = useT();
  const router = useRouter();
  const account = useSignedInAccount();
  const idPrefix = `run-${jobId}`;
  const { usage, loaded, error } = useJobUsage(jobId);
  const [restarting, setRestarting] = useState(false);
  // A Message, like the usage error: said in the language on screen, not the
  // one it was set in.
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

  // The loaded conversation can describe a different turn while a historical
  // row is unavailable. It must never supply that turn's status or metadata.
  // When it is this turn, it stands in for a missing row, and numbers the
  // attempts the row does not list.
  const loadedTurn = fallback?.id === jobId ? fallback : null;
  const facts = runFacts(job, loadedTurn, t);
  const { turnFallback, repo, prompt, model } = facts;
  const attemptNumbers = turnAttemptNumbers(job, loadedTurn);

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
      router.push(`/${restart.id}`);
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
        onOpenGitDiff={onOpenGitDiff}
      />
      {/* The run's measurements: its time, tool calls, memory and processes,
          with the tables they open. Chat no longer draws them under the
          reply, so this is where they are read. Only the turn the page has
          loaded carries them. */}
      {loadedTurn ? (
        <AttemptTurnFooter job={loadedTurn} attemptNo={loadedTurn.attempts.at(-1)?.no ?? 0} />
      ) : null}
    </TabPanel>
  );
}
