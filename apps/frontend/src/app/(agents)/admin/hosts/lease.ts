// What becomes of a server's lease, from its renewal settings and the operations that asked to
// extend it. The Overview and the server's own page say it by the same rule.

import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import { LEASE_SOON_MS } from '../overview/present';
import { hasStopped, isMadeUpFor, isStuck } from './operationWords';

/** The newest request to extend the lease. The API lists operations newest first. */
export function lastAsked(
  { id }: ComputeAllocation,
  operations: ComputeOperation[],
): ComputeOperation | null {
  return (
    operations.find(({ allocation_id, kind }) => allocation_id === id && kind === 'extend') ?? null
  );
}

/**
 * The last renewal of the lease as it is now. An automatic one names the end it was asked at
 * (`renew:<server>:<end>:…`), and a lease that has moved since was renewed another way. One asked
 * for by hand names none, and is over once the server was updated or replaced.
 */
function lastRenewal(
  allocation: ComputeAllocation,
  operations: ComputeOperation[],
): ComputeOperation | null {
  const extend = lastAsked(allocation, operations);
  if (!extend) return null;
  const [by, , end] = extend.request_id.split(':');
  if (by !== 'renew') return isMadeUpFor(extend, operations) ? null : extend;
  return Number(end) === Math.floor(Date.parse(allocation.expires_at ?? '') / 1000) ? extend : null;
}

/** Whether the control plane renews the lease, or replaces the server before it ends. */
const renewsItself = ({ management_mode, policy, rotation }: ComputeAllocation) =>
  management_mode === 'manage' && (policy.enabled || rotation.enabled);

/** What becomes of a server's lease when it ends. */
export type LeaseOutlook = 'refused' | 'renews' | 'unclear' | 'ends' | 'released';

/**
 * Null where it would renew itself and `operations` were not read: a renewal may have been refused,
 * which only they tell.
 */
export function leaseOutlook(
  allocation: ComputeAllocation,
  operations: ComputeOperation[] | null,
  now: number,
): LeaseOutlook | null {
  if (allocation.desired_state === 'absent') return 'released';
  const renewal = lastRenewal(allocation, operations ?? []);
  if (renewal && hasStopped(renewal)) return 'refused';
  if (!renewsItself(allocation)) return 'ends';
  const inDoubt = renewal && (renewal.state === 'unknown' || isStuck(renewal, now));
  // One that has ended was not renewed, as far as anyone has read.
  if (inDoubt || Date.parse(allocation.expires_at ?? '') <= now) return 'unclear';
  return operations === null ? null : 'renews';
}

/** Whether someone has to act on a lease that has `left` to run. */
export function leaseNeedsAttention(outlook: LeaseOutlook | null, left: number): boolean {
  return outlook === 'refused' || (outlook === 'ends' && left <= LEASE_SOON_MS);
}
