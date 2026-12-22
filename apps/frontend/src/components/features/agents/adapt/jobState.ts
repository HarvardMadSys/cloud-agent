import type { AgentJobApi } from '@/lib/api/agents';
import type { AgentGoal, AgentJob, AgentJobState, GoalTurn } from '../types';

/**
 * A turn's own state. Conversation badges read `conversation_state` instead, which shows
 * successful and stopped turns as idle.
 */
export function toDisplayState(job: AgentJobApi): AgentJobState {
  if (job.state !== 'succeeded') return job.state;
  return job.published_pr_url ? 'done' : 'needs_review';
}

/**
 * Recoverable infrastructure failures, listed one by one so a new backend message is an explicit
 * edit here.
 */
const INFRASTRUCTURE_FAILURE_PATTERNS = [
  /lease[ _](?:expired|lost)/i,
  /lease[^.\n]*expir/i,
  /activation lease/i,
  /indeterminate.*(?:turn|admission)/i,
  /turn.*indeterminate/i,
  /context[ _](?:lost|marked lost)/i,
  /native(?: Agent CLI)?[- _](?:context|session|state)/i,
  /finalization expired/i,
  /Session Supervisor/i,
  /resident transport/i,
  /attempt dispatch failed/i,
  /retained (?:sandbox|Agent CLI|chat|session)/i,
  /shared (?:live|chat|supervisor|Agent CLI|member)/i,
];

/**
 * The checkout is over the server's import limit, so a follow-up fails the same way. An archive
 * cut off at the limit names no size.
 */
const REPOSITORY_TOO_LARGE =
  /source (?:checkout|archive)(?: \((\S+ \S+) including its Git objects\))? exceeds this host's (\S+ \S+) retained import size limit/i;

export function isRepositoryTooLarge(detail: string | null | undefined): boolean {
  return Boolean(detail && REPOSITORY_TOO_LARGE.test(detail));
}

/** The site's own setup made the turn impossible; the message ends by asking for an admin. */
const SITE_MISCONFIGURED = /^Site misconfigured:\s*/;

/** The chat's agent is not signed in to its owner's own subscription. */
const SIGN_IN_REQUIRED = /\(subscription_sign_in_required\)/;

export function failureCauseOf(detail: string | null | undefined): AgentJob['failureCause'] {
  if (isRepositoryTooLarge(detail)) return 'repository_too_large';
  if (detail && SITE_MISCONFIGURED.test(detail)) return 'site_misconfigured';
  if (detail && SIGN_IN_REQUIRED.test(detail)) return 'subscription_sign_in_required';
  return undefined;
}

/** The reason alone, for a surface whose title already says the site is misconfigured. */
export function siteMisconfiguredReason(detail: string): string {
  const reason = detail.replace(SITE_MISCONFIGURED, '');
  return reason.charAt(0).toUpperCase() + reason.slice(1);
}

/** Translate infrastructure failures only; task errors stay as they are. */
export function ownerFailureMessage(detail: string): string {
  const reported = /^agent reported an error: ([\s\S]+)$/.exec(detail);
  if (reported) return reported[1].trim();
  if (/^sandbox failed: /.test(detail)) {
    return 'The sandbox failed while running this response.';
  }
  // Written for the owner already, and naming what only an admin can fix.
  if (SITE_MISCONFIGURED.test(detail)) return detail;
  const tooLarge = REPOSITORY_TOO_LARGE.exec(detail);
  if (tooLarge) {
    const [, size, limit] = tooLarge;
    const sizes = [size, `the limit is ${limit}`].filter(Boolean).join('; ');
    return `This repository is larger than this server allows (${sizes}).`;
  }
  if (/^shared Agent CLI turn exceeded its execution timeout/i.test(detail)) {
    return 'This response took too long and was stopped.';
  }
  if (/^cancelled (?:after|by owner)/i.test(detail)) {
    return 'This response was stopped at your request.';
  }
  if (/finalization expired/i.test(detail)) {
    return 'The response finished, but its completion could not be confirmed. Review the response before continuing.';
  }
  if (INFRASTRUCTURE_FAILURE_PATTERNS.some((pattern) => pattern.test(detail))) {
    return 'The connection was interrupted before this response could be confirmed.';
  }
  return detail;
}

/**
 * How one stored turn relates to the goal. Only an automatic round does: a person's turn is not
 * part of the completion protocol.
 */
export function storedGoalTurn(job: AgentJobApi): GoalTurn | undefined {
  if (job.turn_source !== 'goal') return undefined;
  return {
    ...(typeof job.goal_round === 'number' ? { round: job.goal_round } : {}),
    ...(job.goal_round_kind ? { kind: job.goal_round_kind } : {}),
    ...(job.goal_report_parse ? { reportParse: job.goal_report_parse } : {}),
    ...(job.goal_report_outcome ? { reportOutcome: job.goal_report_outcome } : {}),
    ...(job.goal_report_detail ? { reportDetail: job.goal_report_detail } : {}),
  };
}

export function toDisplayGoal(goal: NonNullable<AgentJobApi['goal']>): AgentGoal {
  return {
    objective: goal.objective,
    state: goal.state,
    revision: goal.revision,
    roundsUsed: goal.rounds_used,
    maxRounds: goal.max_rounds,
    ...(goal.pause_reason ? { pauseReason: goal.pause_reason } : {}),
    ...(goal.pause_detail ? { pauseDetail: goal.pause_detail } : {}),
    ...(goal.completion_basis ? { completionBasis: goal.completion_basis } : {}),
  };
}
