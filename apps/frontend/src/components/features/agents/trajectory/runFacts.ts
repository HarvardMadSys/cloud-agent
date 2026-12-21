// What the run panel says about one turn: its state and times, its pull
// request, why it failed or stopped and what to do next, and whether it can be
// restarted in a new session. Worked out from the turn's row, or from the turn
// the page has loaded when the row is missing; the panel's tabs only lay it out.

import { projectKey } from '@/lib/temporaryWorkspace';
import type { Translator } from '@/lib/i18n/translate';
import type { AgentJobApi, AgentJobApiState } from '@/lib/api/agents';
import { formatDuration } from '@/lib/metricFormat';

import { recordedResultUrl } from '../conversation/recordedTurnOutputs';
import type { AgentJob } from '../types';
import { failureCauseOf, isRepositoryTooLarge, ownerFailureMessage } from '../adapt/jobState';
import { hasLostContext, ownerRunNote } from '../conversationJob';

const FALLBACK_STATE: Record<AgentJob['state'], AgentJobApiState> = {
  queued: 'queued',
  running: 'running',
  done: 'succeeded',
  needs_review: 'succeeded',
  failed: 'failed',
  cancelled: 'cancelled',
};

/** How long the turn ran, or that it was not recorded. */
export function elapsedLabel(
  started: string | null,
  finished: string | null,
  t: Translator,
): string {
  const from = started ? Date.parse(started) : NaN;
  const to = finished ? Date.parse(finished) : NaN;
  if (!Number.isFinite(from) || !Number.isFinite(to) || to < from) {
    return t('stepDetails.notRecorded');
  }
  return formatDuration(to - from) ?? t('stepDetails.notRecorded');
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

/** Whether the turn's agent lost the context it would continue from. */
function lostContextOf(
  job: AgentJobApi | null | undefined,
  turnFallback: AgentJob | null,
): boolean {
  return job
    ? job.native_state === 'lost' || job.context_status === 'lost'
    : Boolean(turnFallback && hasLostContext(turnFallback));
}

/** Why a failed or stopped turn ended, in its owner's words. */
function failureNoteOf(
  state: AgentJobApiState | null,
  job: AgentJobApi | null | undefined,
  turnFallback: AgentJob | null,
  t: Translator,
): string | undefined {
  const failedOrStopped = state === 'failed' || state === 'cancelled';
  return failedOrStopped
    ? job?.detail
      ? ownerFailureMessage(job.detail)
      : turnFallback
        ? ownerRunNote(turnFallback)
        : state === 'failed'
          ? t('runDetails.failureMissing')
          : undefined
    : undefined;
}

/** What the owner can do next, after a lost context, a failure or a stop. */
function guidanceOf(
  contextLost: boolean,
  state: AgentJobApiState | null,
  job: AgentJobApi | null | undefined,
  turnFallback: AgentJob | null,
  t: Translator,
): string | null {
  return contextLost
    ? t('runDetails.contextLost')
    : state === 'failed'
      ? t(failedGuidance(job?.detail, turnFallback?.failureCause))
      : state === 'cancelled'
        ? t('runDetails.stoppedFollowUp')
        : null;
}

/** The task a restart sends again, and whether the turn offers one. */
function restartOf(
  state: AgentJobApiState | null,
  job: AgentJobApi | null | undefined,
  turnFallback: AgentJob | null,
): Pick<RunFacts, 'repo' | 'prompt' | 'model' | 'restartable'> {
  // "Restart in a new session" re-issues the same task (repo + prompt) as a
  // fresh job/thread, so it is offered only for a failed run and only when the
  // turn exposed enough to recreate it. A cancelled run is deliberately not
  // offered: its follow-up continues from saved intermediate changes instead.
  // A project key, so a temporary workspace (no repository) restarts as one.
  const repo = job ? projectKey(job.repo) : turnFallback?.repo;
  const prompt = (job?.task_prompt ?? turnFallback?.prompt ?? '').trim();
  const model = job?.model ?? turnFallback?.model;
  const restartable = state === 'failed' && Boolean(repo && prompt && model);
  return { repo, prompt, model, restartable };
}

export type RunFacts = {
  /** The loaded turn standing in for a missing row; null while the row is in hand. */
  turnFallback: AgentJob | null;
  /** Null when neither the row nor the loaded turn says. */
  state: AgentJobApiState | null;
  startedAt: string | null;
  finishedAt: string | null;
  /** The turn's pull request, only when it is a web address. */
  openUrl: string | undefined;
  failureNote: string | undefined;
  guidance: string | null;
  /** The project key the restart runs in, its prompt and its model. */
  repo: string | undefined;
  prompt: string;
  model: string | undefined;
  restartable: boolean;
};

/**
 * What the run panel says about the turn whose row is `job`. `loadedTurn` is
 * the turn the page has loaded when it is this turn, or null; it stands in for
 * a missing row and is never read beside one.
 */
export function runFacts(
  job: AgentJobApi | null | undefined,
  loadedTurn: AgentJob | null,
  t: Translator,
): RunFacts {
  const turnFallback = job ? null : loadedTurn;
  const state = job?.state ?? (turnFallback ? FALLBACK_STATE[turnFallback.state] : null);
  const startedAt = job ? (job.started_at ?? null) : (turnFallback?.startedAt ?? null);
  const finishedAt = job ? (job.finished_at ?? null) : (turnFallback?.finishedAt ?? null);
  // The row is the API's own, not the adapter's projection: it is a link only
  // if it is a web address.
  const openUrl = recordedResultUrl(job ? job.published_pr_url : turnFallback?.prUrl);
  const contextLost = lostContextOf(job, turnFallback);
  const failureNote = failureNoteOf(state, job, turnFallback, t);
  const guidance = guidanceOf(contextLost, state, job, turnFallback, t);
  return {
    turnFallback,
    state,
    startedAt,
    finishedAt,
    openUrl,
    failureNote,
    guidance,
    ...restartOf(state, job, turnFallback),
  };
}
