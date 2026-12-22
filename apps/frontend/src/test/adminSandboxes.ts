import type { AdminSandbox } from '@/lib/api/adminSandboxes';

export const SANDBOX_DEFAULTS = {
  generation: 1,
  deletion_state: 'none',
  deletion_discard: false,
  disk_limit_mib: 0,
  resident_slot_capacity: 8,
  active_operation_count: 0,
} satisfies Partial<AdminSandbox>;
