// What Remove does to a server or one of its nodes, and how each refusal leads on.

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation } from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { isTerminalAllocation } from '../../hosts/serverStatus';

/** The silence after which the control plane believes that a machine is gone. */
const QUIET_SECONDS = 600;

/** A host that takes no turns keeps its status when it goes silent. */
function silent(host: AgentRunnerHost): boolean {
  if (host.status === 'online') return false;
  return host.status !== 'draining' || host.seconds_since_seen > QUIET_SECONDS;
}

/** Whether a removal under way still waits for something that removing now cuts short. */
function removalWaits(host: AgentRunnerHost): boolean {
  return Boolean(host.removal_pending) && (host.slots_used > 0 || (host.sandboxes_left ?? 0) > 0);
}

/** A host to stop. One that does not answer cannot finish anything, so it is not waited for. */
export interface Stop {
  host: string;
  now: boolean;
  silent: boolean;
}

export function stopsOf(hosts: AgentRunnerHost[]): Stop[] {
  return hosts
    .filter((host) => host.status !== 'disabled')
    .map((host) => ({
      host: host.host,
      // A deployment that holds the host is asked about first.
      now: removalWaits(host) || (silent(host) && !host.drain_fence_active),
      silent: silent(host),
    }));
}

/** Whether to ask if the machine is gone: nothing on it answers, and no end of it is known. */
export function mayBeGone(stops: Stop[], allocation: ComputeAllocation | null): boolean {
  if (stops.some((stop) => !stop.silent)) return false;
  return allocation === null ? stops.length > 0 : !isTerminalAllocation(allocation);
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

export interface Refusal {
  words: string;
  /** What to agree to before the next try, which then goes through. */
  agree?: { label: string; as: 'leave' | 'now' };
  /** Where what holds the removal can be settled. */
  lead?: 'release' | 'history' | 'sandboxes' | 'automatic';
}

const LEAVE: Refusal['agree'] = {
  label: 'Leave them on it. Their chats cannot continue until it returns.',
  as: 'leave',
};

const REFUSALS: Record<string, (source: string) => Refusal> = {
  no_move_target: () => ({
    words: 'No other server can take its sandboxes now, or checkpoints are off.',
    agree: LEAVE,
  }),
  cannot_move: () => ({
    words:
      'Some of its sandboxes have no checkpoint that another server can restore, for example ' +
      'because a checkpoint failed. The others still move first.',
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
  host_still_reporting: () => ({
    words:
      'It reported within the last 10 minutes, so its machine is not gone. Release it, or stop ' +
      'its agent and try again later.',
    lead: 'release',
  }),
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

/** What a refusal says and where it leads; `stopping` is a host still to be stopped. */
export function refusalOf(cause: unknown, source: string, stopping: boolean): Refusal {
  const code = cause instanceof APIError ? cause.code : '';
  // Only a removal that has not begun can take the host from its deployment.
  if (code === 'deployment_drain_active')
    return {
      words: 'A deployment is updating it. Try again once that has finished.',
      agree: stopping
        ? { label: 'Do not wait. End the turns it runs, and the update.', as: 'now' }
        : undefined,
    };
  if (Object.hasOwn(REFUSALS, code)) return REFUSALS[code](source);
  return {
    words: getErrorMessage(cause),
    lead: IN_HISTORY.has(code) ? 'history' : undefined,
  };
}
