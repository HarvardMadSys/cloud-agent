// What the run panel says about one turn, worked out from the turn's row, or from the turn the page
// has loaded when the row is missing.

import { createTarget, isNamedProject } from '@/lib/temporaryWorkspace';
import type { Translator } from '@/lib/i18n/translate';
import type { AgentJobApi, AgentJobApiState, CreateAgentJobRequest } from '@/lib/api/agents';
import { formatDuration } from '@/lib/metricFormat';

import { recordedResultUrl } from '../recordedResultUrl';
import type { AgentJob } from '../types';
import { failureCauseOf, isRepositoryTooLarge, ownerFailureMessage } from '../adapt/jobState';
import { recordedJob } from '../adapt/recordedJob';
import { hasLostContext, ownerRunNote } from '../conversationJob';

const FALLBACK_STATE: Record<AgentJob['state'], AgentJobApiState> = {
  queued: 'queued',
  running: 'running',
  done: 'succeeded',
  needs_review: 'succeeded',
  failed: 'failed',
  cancelled: 'cancelled',
};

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

/** What to do about a turn that failed, where its cause asks for something. */
function failedGuidance(
  detail: string | null | undefined,
  cause: AgentJob['failureCause'],
):
  | 'runDetails.repositoryLimit'
  | 'runDetails.siteMisconfigured'
  | 'runDetails.signInRequired'
  | null {
  if (isRepositoryTooLarge(detail) || cause === 'repository_too_large') {
    return 'runDetails.repositoryLimit';
  }
  if (/^Site misconfigured:/i.test(detail ?? '') || cause === 'site_misconfigured') {
    return 'runDetails.siteMisconfigured';
  }
  return (failureCauseOf(detail) ?? cause) === 'subscription_sign_in_required'
    ? 'runDetails.signInRequired'
    : null;
}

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

function guidanceOf(
  contextLost: boolean,
  state: AgentJobApiState | null,
  job: AgentJobApi | null | undefined,
  turnFallback: AgentJob | null,
  t: Translator,
): string | null {
  if (contextLost) return t('runDetails.contextLost');
  const guidance =
    state === 'failed' ? failedGuidance(job?.detail, turnFallback?.failureCause) : null;
  return guidance && t(guidance);
}

/** The server refuses a task without a connection, and runs one without an agent on its default. */
type RestartRequest = CreateAgentJobRequest & { runtime: string; model_connection_id: string };

/**
 * What a restart sends: the turn's message as a fresh task, with the same agent, model, effort and
 * skills, from the branch it was started from as that is now. Null where the turn offers none: only
 * a failed run does, since a cancelled run's follow-up continues from its saved changes. As with
 * Retry, only its owner's own words go again, and only whole, and an upload belongs to the one
 * message it was attached to.
 */
function restartOf(turn: AgentJob | null): RestartRequest | null {
  if (turn?.state !== 'failed') return null;
  const { repo, model, runtime, modelConnectionId, baseRef, reasoningEffort, skills } = turn;
  const prompt = turn.prompt?.trim();
  // A turn on its owner's own plan names it like a connection (`sub_codex`).
  if (!repo || !prompt || !model || !modelConnectionId) return null;
  if (turn.goalTurn || turn.threadPreview || turn.attachmentCount) return null;
  return {
    ...createTarget(repo),
    task_prompt: prompt,
    runtime,
    model,
    model_connection_id: modelConnectionId,
    ...(reasoningEffort ? { reasoning_effort: reasoningEffort } : {}),
    // A project has a branch for each of its repositories.
    ...(baseRef && !isNamedProject(repo) ? { base_ref: baseRef } : {}),
    // None too: left out, the account's defaults of today would apply.
    ...(skills ? { skill_ids: skills.map((skill) => skill.id) } : {}),
  };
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
  /** The task that sends this turn again, or null when it cannot be. */
  restart: RestartRequest | null;
};

/**
 * `loadedTurn` is the turn the page has loaded when it is this turn, or null; it stands in for a
 * missing row and is never read beside one.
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
    restart: restartOf(job?.state === 'failed' ? recordedJob(job) : turnFallback),
  };
}
