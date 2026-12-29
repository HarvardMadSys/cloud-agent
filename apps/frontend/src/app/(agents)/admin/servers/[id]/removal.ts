// What Remove does to a server or one of its nodes, and how each refusal leads on.

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { isTerminalAllocation } from '../../hosts/serverStatus';

/** The silence after which the control plane believes that a machine is gone. */
const QUIET_SECONDS = 600;
/** Three missed reports: a host that takes no turns keeps its status when it goes silent. */
const MISSED_SECONDS = 90;

/**
 * Whether nothing was heard of the host for so long that its machine may be gone. One that
 * registered again was heard of then, before its first report.
 */
function quiet(host: AgentRunnerHost): boolean {
  if (host.status === 'online') return false;
  const neverCame = !host.enrolled && host.last_heartbeat_at === null;
  return neverCame || host.seconds_since_seen > QUIET_SECONDS;
}

/** A host that has missed reports, and may be back in a moment. */
export function missed(host: AgentRunnerHost): boolean {
  return !quiet(host) && host.seconds_since_seen > MISSED_SECONDS;
}

/** Whether a removal under way still waits for something that removing now cuts short. */
function removalWaits(host: AgentRunnerHost): boolean {
  return Boolean(host.removal_pending) && (host.slots_used > 0 || (host.sandboxes_left ?? 0) > 0);
}

/** A host to stop, and why it is not waited for if it is not. */
export interface Stop {
  host: string;
  how: 'wait' | 'gone' | 'now';
  quiet: boolean;
}

function stopOf(host: AgentRunnerHost): Stop {
  const silent = quiet(host);
  let how: Stop['how'] = 'wait';
  // One that does not answer finishes nothing. A deployment that holds it is asked about first.
  if (silent && !host.drain_fence_active) how = 'gone';
  else if (removalWaits(host)) how = 'now';
  return { host: host.host, how, quiet: silent };
}

/** What a yes to the dialog does, as the server is now. */
export interface Plan {
  stops: Stop[];
  /** Whether the administrator may say that the machine is gone. */
  gone: boolean;
  /** Nothing of it is at work, and its machine is still to be given back. */
  release: boolean;
}

export const NOTHING_LEFT: Plan = { stops: [], gone: false, release: false };

export function planOf(
  hosts: AgentRunnerHost[],
  allocation: ComputeAllocation | null,
  operations: ComputeOperation[],
  { done, records }: { done: Stop[]; records: boolean },
): Plan {
  const stopped = new Set(done.map((stop) => stop.host));
  const stops = hosts
    .filter((host) => host.status !== 'disabled' && !stopped.has(host.host))
    .map(stopOf);
  if (!records) return { stops, gone: false, release: false };
  // A host that was removed no longer reports, so its silence counts from then.
  const silent = hosts.every(quiet);
  if (allocation === null)
    return { stops, gone: silent && stops.length + done.length > 0, release: false };
  if (isTerminalAllocation(allocation)) return { stops, gone: false, release: false };
  const gone = silent && mayHaveNoMachine(allocation, operations);
  return {
    stops,
    gone,
    release: !gone && stops.length === 0 && allocation.allowed_actions.includes('retire'),
  };
}

/** Whether two plans ask for the same, so that a yes to one is a yes to the other. */
export function samePlan(one: Plan, other: Plan): boolean {
  return JSON.stringify(one) === JSON.stringify(other);
}

/** What happened to a server while its dialog was open. */
export function changeOf(before: Plan, after: Plan): string {
  const any = (plan: Plan, test: (stop: Stop) => boolean) => plan.stops.some(test);
  const silent = (stop: Stop) => stop.quiet;
  const now = (stop: Stop) => stop.how === 'now';
  if (any(before, silent) && after.stops.length > 0 && !any(after, silent))
    return 'It reports again.';
  if (any(before, now) && after.stops.length > 0 && !any(after, now))
    return 'It is no longer being removed.';
  return 'It changed while this was open.';
}

const NOT_FOUND = new Set(['not_found', 'resource_not_found']);
const NO_RELEASE = new Set(['provider_unavailable', 'inventory_unavailable', 'unmanaged_scope']);
const STOPPED = new Set(['blocked', 'failed', 'unknown']);
/** A release that is still tried after this long is not carried out. */
const RELEASE_HOURS = 1;

function releaseRefused(operations: ComputeOperation[]): boolean {
  const last = operations.find(({ kind }) => kind === 'retire');
  if (!last) return false;
  if (STOPPED.has(last.state)) return true;
  const hours = (Date.now() - Date.parse(last.created_at)) / 3_600_000;
  // Refused for a reason, or accepted and never confirmed.
  const held = last.blocked_reasons.length > 0 || last.step === 'confirming_release';
  return last.state === 'waiting' && held && hours > RELEASE_HOURS;
}

/**
 * Whether the provider has given a reason to think that the machine is gone, or cannot be asked to
 * release it. A machine it still has runs and is billed until it is released. `operations` are
 * newest first.
 */
function mayHaveNoMachine(allocation: ComputeAllocation, operations: ComputeOperation[]): boolean {
  if (allocation.provider_id === 'existing_ssh' || machineless(allocation)) return true;
  const own = operations.filter((operation) => operation.allocation_id === allocation.id);
  const reasons = own.find(({ kind }) => kind === 'inspect')?.blocked_reasons ?? [];
  return (
    reasons.some(({ code }) => NOT_FOUND.has(code)) ||
    allocation.blocked_reasons.some(({ code }) => NO_RELEASE.has(code)) ||
    releaseRefused(own)
  );
}

/** No resource of its provider is recorded for it, and it has no host. */
function machineless(allocation: ComputeAllocation): boolean {
  return (
    allocation.provider_id !== 'existing_ssh' &&
    !allocation.external_id &&
    allocation.nodes.every((node) => node.hosts.length === 0)
  );
}

/** What the administrator states of a machine that does not answer. */
export interface Statement {
  label: string;
  /** What follows from it, or with `known` what holds whether it is made or not. */
  follows: string;
  known: boolean;
}

/** The same of one whose provider has no machine on record. */
function unseenStatement({ state }: ComputeAllocation, source: string): Statement {
  if (state === 'absent')
    return {
      label: `Stop freeing it. I will check ${source} for what is left.`,
      follows: 'A public IP address or a lease may stay allocated there.',
      known: true,
    };
  return {
    label: `I will look for its machine at ${source} and delete it there.`,
    follows: `No machine is on record, but ${source} may have created one, which runs and is billed until it is deleted there, with its address and its lease.`,
    known: true,
  };
}

export function goneStatement(
  allocation: ComputeAllocation | null,
  source: string,
  sandboxes: number | null,
): Statement {
  if (allocation && machineless(allocation)) return unseenStatement(allocation, source);
  const follows = [];
  if (sandboxes !== 0) {
    follows.push(COVERED, 'The files of the others are lost.');
    // Only the end of a managed server marks its sandboxes lost.
    follows.push(
      allocation
        ? 'Their chats’ queued messages fail.'
        : 'If there are any, its record stays among the removed servers until you delete those sandboxes.',
    );
  } else follows.push('It goes off the list with its settings and history.');
  if (allocation && allocation.provider_id !== 'existing_ssh')
    follows.push(`Nothing is released at ${source}: delete what is left there yourself.`);
  return {
    label: 'The machine is gone. Lose what is only on it.',
    follows: follows.join(' '),
    known: false,
  };
}

/** A checkpoint of an earlier state does not count. */
export const COVERED = 'Stopped sandboxes with a current checkpoint continue on another server.';

export type Agreement = 'leave' | 'deployment';

export interface Refusal {
  words: string;
  /** What to agree to before the next try, which then goes through. */
  agree?: { label: string; as: Agreement };
  /** Where what holds the removal can be settled. */
  lead?: 'release' | 'history' | 'sandboxes' | 'automatic';
}

const LEAVE: Refusal['agree'] = {
  label: 'Leave them on it. Their chats cannot continue until it is set up again.',
  as: 'leave',
};

const REFUSALS: Record<string, (source: string) => Refusal> = {
  // Also for sandboxes that wait for any server since an earlier removal.
  no_move_target: () => ({
    words:
      'No other server can take its sandboxes now, or the ones that wait for a server. Add another ' +
      'server first: chats whose sandbox has a checkpoint continue there.',
    agree: {
      label:
        'Remove it now. Chats with a checkpoint wait until another server joins, and the others ' +
        'until this one is set up again.',
      as: 'leave',
    },
  }),
  checkpoints_off: () => ({
    words:
      'Checkpoints are off, so its sandboxes cannot move to another server. Turn them on first.',
    agree: {
      label:
        'Remove it now. Some chats wait until this server is set up again, the others until ' +
        'checkpoints are on and another server is there.',
      as: 'leave',
    },
  }),
  settings_not_applied: () => ({
    words:
      'It has not applied the latest checkpoint settings yet, so its sandboxes cannot move. Try ' +
      'again in a minute.',
    agree: LEAVE,
  }),
  cannot_move: () => ({
    words:
      'Some of its sandboxes have no checkpoint that another server can restore, for example ' +
      'because a checkpoint failed or the server fell silent while they ran. The others still ' +
      'move first.',
    agree: LEAVE,
  }),
  resource_release_required: (source) => ({
    words: `Its machine is still at ${source}. Release it to give it back.`,
    lead: 'release',
  }),
  autoscaling_member_active: (source) => ({
    words: `Its machine is still at ${source}. Release it to give it back.`,
    lead: 'release',
  }),
  // The page may not know it yet, and then says what a removal does now.
  host_still_reporting: () => ({
    words: 'It reported within the last 10 minutes, so its machine is not gone.',
    lead: 'release',
  }),
  removal_not_pending: () => ({ words: 'It is no longer being removed.' }),
  deployment_drain_ended: () => ({ words: 'The update has finished. Remove it again.' }),
  retained_groups_present: () => ({
    words: 'Sandboxes are still kept on it. Delete them first.',
    lead: 'sandboxes',
  }),
  external_operation_unresolved: (source) => ({
    words: `It is not known how an operation at ${source} ended, or it has not ended yet. Settle it in History first.`,
    lead: 'history',
  }),
  pending_compute_operations: () => ({
    words: 'An operation on it has not ended. Wait for it, or stop it in History.',
    lead: 'history',
  }),
  placement_pinned: () => ({
    words: 'New sandboxes start on this server.',
    lead: 'automatic',
  }),
  active_attempts_present: () => ({
    words: 'Its turns have not ended yet. Try again in a minute.',
  }),
};

const IN_HISTORY = new Set(['rotation_in_progress', 'operation_in_flight']);

const NO_WAITING: Refusal['agree'] = {
  label: 'Do not wait. End the turns it runs, and the update.',
  as: 'deployment',
};

/**
 * What a refusal says and where it leads. `stopping` is a host still to be stopped, and `agreed`
 * what the refused try had been allowed.
 */
export function refusalOf(
  cause: unknown,
  source: string,
  stopping: boolean,
  agreed?: Agreement,
): Refusal {
  const code = cause instanceof APIError ? cause.code : '';
  // Only a removal that has not begun can take the host from its deployment.
  if (code === 'deployment_drain_active')
    return {
      words: 'A deployment is updating it. Try again once that has finished.',
      agree: stopping ? NO_WAITING : undefined,
    };
  if (Object.hasOwn(REFUSALS, code)) return REFUSALS[code](source);
  // A backend of before these had codes: what does no harm is offered first.
  if (stopping && code === 'UNKNOWN_ERROR' && (cause as APIError).statusCode === 409)
    return { words: getErrorMessage(cause), agree: agreed ? NO_WAITING : LEAVE };
  return {
    words: getErrorMessage(cause),
    lead: IN_HISTORY.has(code) ? 'history' : undefined,
  };
}
