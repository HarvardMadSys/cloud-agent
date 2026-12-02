import type { AdminSandbox } from '@/lib/api/adminSandboxes';

/**
 * The fields the control plane sends with every sandbox, at their defaults: a
 * first generation, nothing being deleted, no disk quota, the default resident
 * slots, nothing in flight and no snapshot. A test overrides what it exercises.
 */
export const SANDBOX_DEFAULTS = {
  generation: 1,
  deletion_state: 'none',
  deletion_discard: false,
  disk_limit_mib: 0,
  resident_slot_capacity: 8,
  active_operation_count: 0,
  snapshot_state: 'none',
} satisfies Partial<AdminSandbox>;
