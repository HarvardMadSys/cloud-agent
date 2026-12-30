// What becomes of a server's lease, from its renewal settings and the operations that asked to
// extend it. The Overview and the server's own page say it by the same rule.

import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import { LEASE_SOON_MS } from '../overview/present';
import { editAccountHref } from '../settings/servers/addresses';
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

/**
 * Where to enter the token of the server's account again, if it was entered for another address of
 * the provider. Nothing is asked of the provider for the server until then.
 */
export const tokenNeededAt = ({
  blocked_reasons,
  connection_id,
}: ComputeAllocation): string | null =>
  blocked_reasons.some(({ code }) => code === 'credential_address_changed')
    ? editAccountHref(connection_id)
    : null;

/**
 * Why nothing is asked for a lease that the control plane is to renew: the provider refuses the
 * credential of the account, or its last answer named no end to renew before.
 */
function whyNotAsked({
  blocked_reasons,
  expiration_known,
}: ComputeAllocation): 'accountRefused' | 'endUnknown' | null {
  if (blocked_reasons.some(({ code }) => code === 'credential_rejected')) return 'accountRefused';
  return expiration_known ? null : 'endUnknown';
}

/** Whether the control plane renews the lease, or replaces the server before it ends. */
const renewsItself = ({ management_mode, policy, rotation }: ComputeAllocation) =>
  management_mode === 'manage' && (policy.enabled || rotation.enabled);

/** What becomes of a server's lease when it ends. */
export type LeaseOutlook =
  | 'accountNeedsToken'
  | 'refused'
  | 'accountRefused'
  | 'endUnknown'
  | 'renews'
  | 'unclear'
  | 'ends'
  | 'released';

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
  // Before a refusal: another request would be of no use until then.
  if (renewsItself(allocation) && tokenNeededAt(allocation)) return 'accountNeedsToken';
  const renewal = lastRenewal(allocation, operations ?? []);
  if (renewal && hasStopped(renewal)) return 'refused';
  if (!renewsItself(allocation)) return 'ends';
  const unasked = whyNotAsked(allocation);
  if (unasked) return unasked;
  const inDoubt = renewal && (renewal.state === 'unknown' || isStuck(renewal, now));
  // One that has ended was not renewed, as far as anyone has read.
  if (inDoubt || Date.parse(allocation.expires_at ?? '') <= now) return 'unclear';
  return operations === null ? null : 'renews';
}

/** Whether someone has to act on a lease that has `left` to run. */
export function leaseNeedsAttention(outlook: LeaseOutlook | null, left: number): boolean {
  if (outlook === 'refused' || outlook === 'accountNeedsToken') return true;
  const unrenewed = outlook === 'ends' || outlook === 'accountRefused' || outlook === 'endUnknown';
  return unrenewed && left <= LEASE_SOON_MS;
}
