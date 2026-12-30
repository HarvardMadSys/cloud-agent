import type { AdminSandboxHistoryEvent } from '@/lib/api/adminSandboxes';

/** What the server records of a sandbox, in the console's words. Any other is said as it is. */
const EVENTS: Record<string, string> = {
  admin_delete_requested: 'Deletion requested',
  admin_inventory_archived: 'Removed from the list',
  admin_inventory_restored: 'Put back on the list',
  admin_restore_allowed: 'Restore from the checkpoint allowed',
  admin_stop_requested: 'Stop requested',
  deleted_sessions_stop_requested: 'Stop requested, its tasks are deleted',
  deletion_archive_verified: 'Archive in S3 verified',
  deletion_retry_budget_exhausted: 'Deletion retries stopped',
  deletion_retry_resumed: 'Deletion resumed',
  deletion_state_changed: 'Deletion changed',
  erasure_copy_absent: 'No copy on the server',
  inventory_visibility_changed: 'List entry changed',
  move_out_stop_requested: 'Stop requested, to leave its server',
  server_reclaimed: 'Server given back',
};

export function eventLabel(value: string): string {
  if (Object.hasOwn(EVENTS, value)) return EVENTS[value];
  const label = value.trim().replace(/[._-]+/g, ' ');
  return label ? label[0].toUpperCase() + label.slice(1) : 'Lifecycle event';
}

const SANDBOX: Record<string, string> = { cold: 'checkpoint only' };
const DELETION: Record<string, string> = { none: 'not requested', archived: 'archived to S3' };
const ENTRY: Record<string, string> = { visible: 'on the list', archived: 'removed' };

/** Which states an event goes from and to: the sandbox's own, its deletion's or its entry's. */
function wordsFor(type: string): Record<string, string> {
  if (type.includes('inventory')) return ENTRY;
  return type.includes('delet') && !type.includes('stop') ? DELETION : SANDBOX;
}

/** The states of a sandbox with a container. One with only its checkpoint has none, for example. */
const WITH_CONTAINER = new Set(['running', 'stopping', 'stopped']);

/** `idle → stopped`, or null for an event that changed no state. */
export function changeOf(
  { event_type, from_state: from, to_state: to }: AdminSandboxHistoryEvent,
  /** The sandbox was deleted by it, and not lost. */
  deleted = false,
): string | null {
  if (!from && !to) return null;
  const words = wordsFor(event_type);
  const word = (state: string) => words[state] ?? state.replaceAll('_', ' ');
  if (!from) return word(to!);
  const end = WITH_CONTAINER.has(from) ? 'container removed' : 'deleted';
  return `${word(from)} → ${deleted ? end : to ? word(to) : 'unknown'}`;
}

/**
 * The events at which a sandbox went because its deletion was carried out. The control plane
 * records both changes at the same moment, so what happened before them need not be read for it.
 */
export function deletedAt(events: AdminSandboxHistoryEvent[]): ReadonlySet<number> {
  const ends = new Set(
    events
      .filter((event) => event.event_type === 'deletion_state_changed')
      .filter(({ to_state }) => to_state === 'deleted')
      .map(({ created_at }) => created_at),
  );
  return new Set(
    events
      .filter(({ event_type, to_state }) => event_type === 'state_changed' && to_state === 'lost')
      .filter(({ created_at }) => ends.has(created_at))
      .map(({ id }) => id),
  );
}
