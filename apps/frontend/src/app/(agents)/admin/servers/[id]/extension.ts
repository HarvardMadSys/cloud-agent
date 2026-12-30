// What the Extend dialog asks for, and what it knows of the requests made before.

import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';

import { lastAsked } from '../../hosts/lease';
import { hasStopped, isInProgress, words } from '../../hosts/operationWords';

const HOUR_MS = 3_600_000;
const WEEK_HOURS = 7 * 24;
/** How long a request that was granted counts as just made. */
const JUST_NOW_MS = 10 * 60_000;
/** The server reads a year of four digits. */
const LATEST_MS = Date.UTC(9999, 11, 31);

/** What is typed in the dialog. */
export interface Extension {
  /** By how much. Null while nothing is typed. */
  hours: number | null;
  /** The local time chosen in place of `hours`, as a `datetime-local` value. Null for `hours`. */
  until: string | null;
  reason: string;
  /** What `hours` counts from where the lease has ended, or its end is not known. */
  now: number;
}

export const newExtension = (reason: string, hours: number | null = WEEK_HOURS): Extension => ({
  hours,
  until: null,
  reason,
  now: Date.now(),
});

/** A request whose answer did not arrive, which the page keeps for its server. */
export interface LostRequest {
  id: string;
  typed: Extension;
  target: string;
  /** The end of the lease when it was asked. */
  before: string | null;
}

/** Whether the request may have arrived although it failed: a refusal says that it was read. */
export const mayHaveArrived = (cause: unknown) =>
  !(cause instanceof APIError) ||
  cause.statusCode === undefined ||
  cause.statusCode === 408 ||
  cause.statusCode >= 500;

export const time = (value: string | null) => Date.parse(value ?? '') || 0;

/** Whether the lease ends later than when `lost` was asked for. */
export const hasMovedOn = (lost: LostRequest, { expires_at }: ComputeAllocation) =>
  time(expires_at) > time(lost.before);

/** The end that is asked for, or why it cannot be. Both are null while nothing is typed. */
export function targetOf(
  { hours, until, now }: Extension,
  { expires_at }: ComputeAllocation,
): { target: string | null; refusal: string | null } {
  const from = Math.max(time(expires_at), now);
  if (until === null ? hours === null : until === '') return { target: null, refusal: null };
  if (until === null && !(Number(hours) > 0))
    return { target: null, refusal: 'Enter a number above 0' };
  const end = until === null ? from + Number(hours) * HOUR_MS : new Date(until).getTime();
  // A picker takes a year past 9999, which may not parse at all.
  if (!(end < LATEST_MS)) return { target: null, refusal: 'This is too far ahead' };
  if (end <= from) {
    const lasts = time(expires_at) > now;
    return {
      target: null,
      refusal: lasts ? 'The lease already lasts until then' : 'This time has passed',
    };
  }
  return { target: new Date(end).toISOString(), refusal: null };
}

/** A time as a `datetime-local` value, to the minute. */
export function localMinute(value: string | number): string {
  const at = new Date(value);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

/** The last request for the lease where it is open, was just made, or is the one that was lost. */
export function recentRequest(
  allocation: ComputeAllocation,
  operations: ComputeOperation[],
  lost: LostRequest | null,
  now: number,
): ComputeOperation | null {
  const last = lastAsked(allocation, operations);
  if (!last) return null;
  const known = isOpen(last) || last.request_id === lost?.id;
  return known || now - Date.parse(last.created_at) < JUST_NOW_MS ? last : null;
}

/** The end that a granted request is known to have led to, or at least asked for. */
export function grantedEnd({ result }: ComputeOperation, target: string): string {
  const seen = result?.actual_expires_at;
  return typeof seen === 'string' ? seen : target;
}

/** Why a request came to nothing so far, in the words of the control plane. */
export function reasonOf({ message, step, blocked_reasons }: ComputeOperation): string {
  const more = blocked_reasons.map((reason) => reason.message).filter((text) => text !== message);
  return [message || words(step), ...more].join(' ');
}

/** Whether the request came to nothing, or nobody knows what came of it. */
export const needsReason = (operation: ComputeOperation) =>
  hasStopped(operation) || operation.state === 'unknown';

const isOpen = ({ state }: ComputeOperation) => isInProgress(state) || state === 'unknown';

/** Whether another request would come on top of this one, and so is to be chosen anew. */
export const addsTo = (recent: ComputeOperation | null) =>
  recent !== null && (isOpen(recent) || recent.state === 'succeeded');
