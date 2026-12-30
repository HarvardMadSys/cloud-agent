import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import { STALE_AFTER_HOURS } from '../audit/describe';

/** What each kind does, for a server whose name follows, and for one without a name here. */
const DOES: Record<string, (name: string | undefined) => string> = {
  import: (name) => `Import ${name ?? 'a server'}`,
  inspect: (name) => (name ? `Check the server, ${name}` : 'Check a server'),
  extend: (name) => (name ? `Renew the lease, ${name}` : 'Renew a lease'),
  retire: (name) => `Release ${name ?? 'a server'}`,
  rotate: (name) => (name ? `Replace the server, ${name}` : 'Replace a server'),
  discard: (name) => (name ? `Release the unused replacement, ${name}` : 'Release a replacement'),
  upgrade: (name) => (name ? `Update the server, ${name}` : 'Update a server'),
};

/** What an operation does, and to which server. Its record may be gone, or not made yet. */
export function operationTitle(
  { kind, allocation_id }: ComputeOperation,
  servers: ComputeAllocation[],
): string {
  const server = servers.find(({ id }) => id === allocation_id);
  if (kind === 'acquire')
    return `${server?.provider_id === 'existing_ssh' ? 'Add' : 'Create'} ${server?.name ?? 'a server'}`;
  return DOES[kind]?.(server?.name) ?? [words(kind), server?.name].filter(Boolean).join(', ');
}

const STATES: Record<ComputeOperation['state'], string> = {
  pending: 'Queued',
  running: 'Running',
  waiting: 'Waiting',
  blocked: 'Stopped',
  succeeded: 'Done',
  failed: 'Failed',
  unknown: 'Unknown',
  cancelled: 'Cancelled',
};
export const operationState = ({ state }: ComputeOperation) => STATES[state] ?? words(state);

/** Whether it ended without success, or waits for an administrator to go on. */
export const hasStopped = ({ state }: Pick<ComputeOperation, 'state'>) =>
  state === 'failed' || state === 'blocked';

/**
 * Whether the server was updated or replaced after an operation, so that nobody has to act on one
 * that stopped. The API lists that success with the last renewal, however long ago both were.
 */
export function isMadeUpFor(
  { allocation_id, created_at }: ComputeOperation,
  operations: ComputeOperation[],
): boolean {
  return operations.some(
    (later) =>
      later.allocation_id === allocation_id &&
      later.state === 'succeeded' &&
      (later.kind === 'upgrade' || later.kind === 'rotate') &&
      Date.parse(later.created_at) > Date.parse(created_at),
  );
}

const IN_PROGRESS = new Set(['pending', 'running', 'waiting']);
export const isInProgress = (state: string) => IN_PROGRESS.has(state);

/** Whether an operation that is not over has not moved for so long that it may be stuck. */
export const isStuck = ({ state, updated_at }: ComputeOperation, now: number) =>
  isInProgress(state) && now - Date.parse(updated_at) >= STALE_AFTER_HOURS * 3_600_000;

/** `waiting_for_drain` as `Waiting for drain`. */
export function words(code: string): string {
  const text = code.replaceAll('_', ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}
