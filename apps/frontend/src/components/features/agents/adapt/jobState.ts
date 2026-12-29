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

/**
 * An environment's or a repository's own script failed. The rest of the message is the script's
 * output, whose words say nothing about the platform.
 */
const SCRIPT_FAILED = /^(?:Environment (setup|update|start)|setup) failed \((-?\d+)\): ?([\s\S]*)$/;

/** The line `scriptFailureMessage` writes, which a script's output may follow. */
const SCRIPT_FAILURE_LINE =
  /^The environment’s (?:setup|update|start) script failed with exit code -?\d+\.(?:\n|$)/;

/** Says which of the environment's scripts failed, over its output; undefined for any other. */
export function scriptFailureMessage(detail: string): string | undefined {
  const [, phase, code, output] = SCRIPT_FAILED.exec(detail) ?? [];
  if (!phase) return undefined;
  return `The environment’s ${phase} script failed with exit code ${code}.\n${output}`.trim();
}

export function isScriptFailureMessage(text: string): boolean {
  return SCRIPT_FAILURE_LINE.test(text);
}

export function isRepositoryTooLarge(detail: string | null | undefined): boolean {
  return Boolean(detail && !SCRIPT_FAILED.test(detail) && REPOSITORY_TOO_LARGE.test(detail));
}

/** The site's own setup made the turn impossible; the message ends by asking for an admin. */
const SITE_MISCONFIGURED = /^Site misconfigured:\s*/;

/** The chat's agent is not signed in to its owner's own subscription. */
const SIGN_IN_REQUIRED = /\(subscription_sign_in_required\)/;

export function failureCauseOf(detail: string | null | undefined): AgentJob['failureCause'] {
  if (detail && SCRIPT_FAILED.test(detail)) return undefined;
  if (isRepositoryTooLarge(detail)) return 'repository_too_large';
  if (detail && SITE_MISCONFIGURED.test(detail)) return 'site_misconfigured';
  if (detail && SIGN_IN_REQUIRED.test(detail)) return 'subscription_sign_in_required';
  return undefined;
}

/** The agent held a sign-in, and the vendor did not accept it. */
const SIGN_IN_REFUSED =
  /^.+ did not accept the sign-in that .+ uses in this chat\. .+ says: “([\s\S]*)” (Send your message again\.)?/;

export interface SignInRefusal {
  /** What the agent said of it. */
  said: string;
  /** The vendor may be in trouble and the sign-in good: the message can be tried again first. */
  mayPass: boolean;
}

/** The refusal that ended a turn on the sign-in its agent held; null when it held none. */
export function signInRefusal(detail: string | null | undefined): SignInRefusal | null {
  if (!detail || failureCauseOf(detail) !== 'subscription_sign_in_required') return null;
  const refused = SIGN_IN_REFUSED.exec(detail);
  return refused && { said: refused[1], mayPass: refused[2] !== undefined };
}

/** The reason alone, for a surface whose title already says the site is misconfigured. */
export function siteMisconfiguredReason(detail: string): string {
  const reason = detail.replace(SITE_MISCONFIGURED, '');
  return reason.charAt(0).toUpperCase() + reason.slice(1);
}

/** The agent ended the turn itself when its time limit stopped it, so the chat goes on. */
const TIME_LIMIT = /^shared Agent CLI turn exceeded its execution timeout of (\d+) seconds/i;

function limitText(seconds: number): string {
  const [size, unit] =
    seconds % 3600 === 0 ? [3600, 'hour'] : seconds % 60 === 0 ? [60, 'minute'] : [1, 'second'];
  const count = seconds / size;
  return `${count} ${unit}${count === 1 ? '' : 's'}`;
}

/** The run was cut short, and the chat goes on: `cloud_agent_shared/interrupted_runs.py`. */
const RUN_INTERRUPTED =
  /^([\s\S]*?)\s*This run was interrupted\.( Your message did not reach the agent\.)?(?:[\s\S]*?go on\. \(([\s\S]+?)\)?$)?/;

/** What an interrupted run says, after why the platform stopped it and before why it broke off. */
function interruptedMessage(
  before: string,
  notSent: string | undefined,
  reason: string | undefined,
): string {
  return [
    before,
    notSent
      ? `This run was interrupted.${notSent} Send it again to go on.`
      : 'This run was interrupted. The agent may have worked on for a while, and commands it started may go on until your next message. It may not remember your message or its last steps. Check the files, then send a message to go on.',
    reason ? `Reason: ${ownerFailureMessage(reason)}` : '',
  ]
    .filter(Boolean)
    .join(' ');
}

/**
 * The runner's reasons in `turn/run_failure.py`. The agent received the message only with the
 * last one, whose task can't continue.
 */
const RUNNER_FAILURES = new Map([
  [
    'sandbox could not be prepared for this message',
    'The sandbox could not be prepared, so the agent did not receive this message.',
  ],
  [
    'sandbox has no process left for this message',
    'The sandbox ran out of processes. Send the message again.',
  ],
  [
    'sandbox has no disk space left for this message',
    'The sandbox’s disk is full. Delete files in its terminal, then send the message again.',
  ],
  [
    'agent could not be started for this message',
    'The agent could not be started, so it did not receive this message.',
  ],
  [
    'sandbox service stopped responding before the response finished',
    'The sandbox service stopped responding, so this response could not finish. Send the message again in a new task.',
  ],
]);

/** Translate infrastructure failures only; task errors stay as they are. */
export function ownerFailureMessage(detail: string): string {
  if (SCRIPT_FAILED.test(detail)) return scriptFailureMessage(detail) ?? detail;
  const interrupted = RUN_INTERRUPTED.exec(detail);
  if (interrupted) return interruptedMessage(interrupted[1], interrupted[2], interrupted[3]);
  const reported = /^agent reported an error: ([\s\S]+)$/.exec(detail);
  if (reported) return reported[1].trim();
  if (/^sandbox failed: /.test(detail)) {
    return 'The sandbox failed while running this response.';
  }
  const failure = RUNNER_FAILURES.get(detail);
  if (failure) return failure;
  if (/^agent server failed: /.test(detail)) {
    return 'The agent stopped responding, so this response could not finish.';
  }
  // Written for the owner already, and naming what only an admin can fix.
  if (SITE_MISCONFIGURED.test(detail)) return detail;
  const tooLarge = REPOSITORY_TOO_LARGE.exec(detail);
  if (tooLarge) {
    const [, size, limit] = tooLarge;
    const sizes = [size, `the limit is ${limit}`].filter(Boolean).join('; ');
    return `This repository is larger than this server allows (${sizes}).`;
  }
  const timeLimit = TIME_LIMIT.exec(detail);
  if (timeLimit) {
    const limit = limitText(Number(timeLimit[1]));
    return `This response reached the time limit of ${limit} and was stopped. Send a message to continue.`;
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
