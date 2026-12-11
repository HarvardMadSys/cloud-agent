'use client';

// Run details, scoped to one turn.
//
// The previous drawer described "the run" while the page could move on to a
// later turn, so its numbers silently changed meaning. This one is opened from
// a specific turn and reads that job only: its own status, its own attempts,
// its own ledger snapshot.

import { apiRepo, projectKey } from '@/lib/temporaryWorkspace';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useSignedInAccount, useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import { failure, say, type Message, type Translator } from '@/lib/i18n/translate';

import {
  createAgentJob,
  getAgentJobUsage,
  type AgentJobApi,
  type AgentJobApiState,
  type AgentJobUsageApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { StoredEvent } from './trajectorySteps';
import { useAgentReads } from '../AgentReadProvider';

import {
  DetailRow,
  DetailRows,
  DetailSection,
  DownloadButton,
  EmptyNote,
  StoredRecord,
  TabPanel,
  recordedAt,
  recordedCount,
} from './StepDetailParts';
import { recordedResultUrl } from '../conversation/recordedTurnOutputs';
import { formatDuration } from '../conversation/TurnFooter';
import { usageSourceKey } from '../composer/providedModels';
import type { AgentJob } from '../types';
import { isOlderUsage, onAgentRecordsChanged } from '../agentPush';
import { failureCauseOf, isRepositoryTooLarge, ownerFailureMessage } from '../adapt/jobState';
import { hasLostContext, ownerRunNote } from '../conversationJob';

import type { RunTab } from './trajectoryInspectorTabs';

const STATE_LABEL: Record<AgentJobApiState, TranslationKey> = {
  queued: 'turnNavigation.state.queued',
  running: 'turnNavigation.state.running',
  succeeded: 'turnNavigation.state.needsReview',
  failed: 'turnNavigation.state.failed',
  cancelled: 'turnNavigation.state.cancelled',
};

const FALLBACK_STATE: Record<AgentJob['state'], AgentJobApiState> = {
  queued: 'queued',
  running: 'running',
  done: 'succeeded',
  needs_review: 'succeeded',
  failed: 'failed',
  cancelled: 'cancelled',
};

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

function elapsedLabel(started: string | null, finished: string | null, t: Translator): string {
  const from = started ? Date.parse(started) : NaN;
  const to = finished ? Date.parse(finished) : NaN;
  if (!Number.isFinite(from) || !Number.isFinite(to) || to < from) {
    return t('stepDetails.notRecorded');
  }
  return formatDuration(to - from) ?? t('stepDetails.notRecorded');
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

/**
 * The heading of one attempt's events in the Raw tab: numbered within its
 * turn, or, when the page has no number for it, called by its id. One event
 * is "1 event".
 */
function attemptEventsTitle(
  t: Translator,
  attemptId: number,
  count: number,
  attemptNo: number | undefined,
): string {
  const one = count === 1;
  if (attemptNo === undefined) {
    return t(one ? 'runDetails.attemptIdEvents.one' : 'runDetails.attemptIdEvents.other', {
      id: attemptId,
      count,
    });
  }
  return t(one ? 'runDetails.attemptEvents.one' : 'runDetails.attemptEvents.other', {
    attempt: attemptNo,
    count,
  });
}

/** A provided-model turn says it ran on this deployment's key; an owner's turn shows nothing. */
function UsageSourceRow({ usage }: { usage: Parameters<typeof usageSourceKey>[0] }) {
  const t = useT();
  const sourceKey = usageSourceKey(usage);
  if (!sourceKey) return null;
  return (
    <DetailRows>
      <DetailRow label={t('runDetails.cost')}>{t(sourceKey)}</DetailRow>
    </DetailRows>
  );
}

/** What to do about a turn that failed, by why it failed. */
function failedGuidance(
  detail: string | null | undefined,
  cause: AgentJob['failureCause'],
):
  | 'runDetails.repositoryLimit'
  | 'runDetails.siteMisconfigured'
  | 'runDetails.signInRequired'
  | 'runDetails.followUp' {
  if (isRepositoryTooLarge(detail) || cause === 'repository_too_large') {
    return 'runDetails.repositoryLimit';
  }
  if (/^Site misconfigured:/i.test(detail ?? '') || cause === 'site_misconfigured') {
    return 'runDetails.siteMisconfigured';
  }
  return (failureCauseOf(detail) ?? cause) === 'subscription_sign_in_required'
    ? 'runDetails.signInRequired'
    : 'runDetails.followUp';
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
  const turnFallback = job ? null : loadedTurn;
  const state = job?.state ?? (turnFallback ? FALLBACK_STATE[turnFallback.state] : null);
  const startedAt = job ? (job.started_at ?? null) : (turnFallback?.startedAt ?? null);
  const finishedAt = job ? (job.finished_at ?? null) : (turnFallback?.finishedAt ?? null);
  const attemptRows = job?.attempt_telemetry ?? [];
  const attemptNumbers = turnAttemptNumbers(job, loadedTurn);
  // The row is the API's own, not the adapter's projection: it is a link only
  // if it is a web address.
  const openUrl = recordedResultUrl(job ? job.published_pr_url : turnFallback?.prUrl);
  const contextLost = job
    ? job.native_state === 'lost' || job.context_status === 'lost'
    : Boolean(turnFallback && hasLostContext(turnFallback));
  const failedOrStopped = state === 'failed' || state === 'cancelled';
  const failureNote = failedOrStopped
    ? job?.detail
      ? ownerFailureMessage(job.detail)
      : turnFallback
        ? ownerRunNote(turnFallback)
        : state === 'failed'
          ? t('runDetails.failureMissing')
          : undefined
    : undefined;
  const guidance = contextLost
    ? t('runDetails.contextLost')
    : state === 'failed'
      ? t(failedGuidance(job?.detail, turnFallback?.failureCause))
      : state === 'cancelled'
        ? t('runDetails.stoppedFollowUp')
        : null;

  // "Restart in a new session" re-issues the same task (repo + prompt) as a
  // fresh job/thread, so it is offered only for a failed run and only when the
  // turn exposed enough to recreate it. A cancelled run is deliberately not
  // offered: its follow-up continues from saved intermediate changes instead.
  // A project key, so a temporary workspace (no repository) restarts as one.
  const repo = job ? projectKey(job.repo) : turnFallback?.repo;
  const prompt = (job?.task_prompt ?? turnFallback?.prompt ?? '').trim();
  const model = job?.model ?? turnFallback?.model;
  // The button stays while a restart is on its way, says so and refuses a
  // second one, so focus stays on it then and after a failure. It is marked
  // aria-disabled rather than disabled, which a browser may take focus from.
  const restartable = state === 'failed' && Boolean(repo && prompt && model);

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
    if (!loaded) {
      return (
        <TabPanel idPrefix={idPrefix} tab="usage">
          <EmptyNote>{t('runDetails.loadingUsage')}</EmptyNote>
        </TabPanel>
      );
    }
    if (!usage) {
      return (
        <TabPanel idPrefix={idPrefix} tab="usage">
          <EmptyNote>{error ?? t('runDetails.noUsage')}</EmptyNote>
        </TabPanel>
      );
    }
    return (
      <TabPanel idPrefix={idPrefix} tab="usage">
        <h4 className="text-[11px] font-medium uppercase tracking-wide text-gray-500 dark:text-gray-400">
          {t('runDetails.usageTitle', { number: turnNo })}
        </h4>
        {error ? <p className="text-[11px] text-red-600 dark:text-red-400">{error}</p> : null}
        <UsageSourceRow usage={usage} />
        <DetailSection title={t('runDetails.reported')}>
          <DetailRows>
            <DetailRow label={t('runDetails.inputTokens')}>
              {recordedCount(usage.runtime.input_tokens, t)}
            </DetailRow>
            <DetailRow label={t('stepDetails.outputTokens')}>
              {recordedCount(usage.runtime.output_tokens, t)}
            </DetailRow>
            <DetailRow label={t('runDetails.cacheRead')}>
              {recordedCount(usage.runtime.cache_read_tokens, t)}
            </DetailRow>
          </DetailRows>
          <p className="text-[11px] text-muted">{t('runDetails.usageNote')}</p>
        </DetailSection>
      </TabPanel>
    );
  }

  if (tab === 'raw') {
    const log = runEvents.map((event) => JSON.stringify(event)).join('\n');
    return (
      <TabPanel idPrefix={idPrefix} tab="raw">
        <div className="flex items-center justify-between gap-2">
          <p className="text-gray-500 dark:text-gray-400">
            {t(runEvents.length === 1 ? 'runDetails.events.one' : 'runDetails.events.other', {
              count: runEvents.length,
              number: turnNo,
            })}
          </p>
          <DownloadButton text={log} filename={`run-turn-${turnNo}-events.ndjson`} />
        </div>
        {attempts.length === 0 ? (
          <EmptyNote>{t('runDetails.noEvents')}</EmptyNote>
        ) : (
          attempts.map(([attemptId, list]) => (
            <DetailSection
              key={attemptId}
              title={attemptEventsTitle(t, attemptId, list.length, attemptNumbers.get(attemptId))}
            >
              <div className="space-y-1.5">
                {list.map((event) => (
                  <StoredRecord
                    key={event.id}
                    title={`#${event.id} · ${event.event_type} · seq ${event.seq}`}
                    event={event}
                  />
                ))}
              </div>
            </DetailSection>
          ))
        )}
        <p className="text-[11px] text-muted">{t('runDetails.exportNote', { number: turnNo })}</p>
      </TabPanel>
    );
  }

  return (
    <TabPanel idPrefix={idPrefix} tab="overview">
      <section
        aria-label={t('runDetails.summary', { number: turnNo })}
        className={`rounded-xl border p-4 ${
          state === 'failed'
            ? 'border-red-200 bg-red-50/60 dark:border-red-500/25 dark:bg-red-500/5'
            : 'border-gray-200 bg-gray-50 dark:border-white/10 dark:bg-white/5'
        }`}
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-xs text-gray-500 dark:text-gray-400">
              {t('turnNavigation.turn', { turn: turnNo })}
            </p>
            <h3
              className={`mt-1 text-lg font-semibold ${state === 'failed' ? 'text-red-800 dark:text-red-300' : 'text-gray-900 dark:text-gray-100'}`}
            >
              {state ? t(STATE_LABEL[state]) : t('runDetails.notRecorded')}
            </h3>
          </div>
          <div className="text-right">
            <p className="text-xs text-gray-500 dark:text-gray-400">{t('runDetails.elapsed')}</p>
            <p className="mt-1 text-sm font-medium tabular-nums text-gray-800 dark:text-gray-200">
              {elapsedLabel(startedAt, finishedAt, t)}
            </p>
          </div>
        </div>
        {failureNote ? (
          <p className="mt-3 text-sm leading-relaxed text-gray-800 [overflow-wrap:anywhere] dark:text-gray-200">
            {failureNote}
          </p>
        ) : null}
        {guidance ? (
          <p className="mt-2 text-xs leading-relaxed text-gray-600 dark:text-gray-300">
            {guidance}
          </p>
        ) : null}
        {restartable ? (
          <div className="mt-4">
            {restartError ? (
              <p className="text-[11px] text-red-600 dark:text-red-400">{say(t, restartError)}</p>
            ) : null}
            <button
              type="button"
              onClick={restartInNewSession}
              aria-disabled={restarting || undefined}
              className="ui-focus-ring inline-flex min-h-9 items-center rounded-lg border border-red-200 bg-white px-3 py-2 text-xs font-medium text-red-700 transition-colors hover:border-red-300 hover:bg-red-50 aria-disabled:opacity-60 dark:border-red-500/30 dark:bg-transparent dark:text-red-300 dark:hover:border-red-500/50 dark:hover:bg-red-500/10"
            >
              {restarting ? t('runDetails.restarting') : t('runDetails.restart')}
            </button>
          </div>
        ) : null}
      </section>
      <DetailRows>
        <DetailRow label={t('stepDetails.started')}>{recordedAt(startedAt, t)}</DetailRow>
        <DetailRow label={t('stepDetails.finished')}>{recordedAt(finishedAt, t)}</DetailRow>
        <DetailRow label={t('runDetails.runtime')}>
          {job?.runtime ?? turnFallback?.runtime ?? t('stepDetails.notRecorded')}
        </DetailRow>
        <DetailRow label={t('stepDetails.model')}>
          {job?.model ?? turnFallback?.model ?? t('stepDetails.notRecorded')}
        </DetailRow>
        <DetailRow label={t('runDetails.reasoning')}>
          {job?.reasoning_effort ?? turnFallback?.reasoningEffort ?? t('effort.auto')}
        </DetailRow>
      </DetailRows>

      {attemptRows.length ? (
        <DetailSection title={t('runDetails.attempts')}>
          <ul className="space-y-1">
            {attemptRows.map((attempt) => (
              <li
                key={attempt.attempt_id}
                className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 rounded border border-gray-200 px-2.5 py-1.5 text-[12px] dark:border-white/10"
              >
                <span className="font-medium text-gray-800 dark:text-gray-200">
                  {t('turnNavigation.attempt', { attempt: attempt.attempt_no })}
                </span>
                <span className="text-gray-500 dark:text-gray-400">
                  {attempt.continuity_mode ?? t('runDetails.noContinuity')}
                </span>
                <span className="text-gray-500 dark:text-gray-400">
                  {attempt.context_status ?? t('runDetails.noContext')}
                </span>
                <span className="ml-auto tabular-nums text-gray-500 dark:text-gray-400">
                  {formatDuration(attempt.duration_ms) ?? t('runDetails.noDuration')}
                </span>
              </li>
            ))}
          </ul>
        </DetailSection>
      ) : null}

      <DetailSection title={t('runDetails.workspace')}>
        <button
          type="button"
          onClick={onOpenGitDiff}
          className="ui-focus-ring inline-flex min-h-9 items-center rounded-lg border border-gray-200 px-3 py-2 text-xs font-medium text-gray-600 transition-colors hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-300 dark:hover:border-white/20 dark:hover:text-gray-50"
        >
          {t('runDetails.openDiff')}
        </button>
        <p className="text-[11px] text-muted">{t('runDetails.diffNote')}</p>
        {openUrl ? (
          <a
            href={openUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[11px] font-medium text-crimson hover:underline dark:text-crimson-light"
          >
            {t('runDetails.openDraftPr')}
          </a>
        ) : null}
      </DetailSection>
    </TabPanel>
  );
}
