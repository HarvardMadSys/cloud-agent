import { getAdminSandboxTrajectory, type AdminSandboxState } from '@/lib/api/adminSandboxes';

import { adminKept } from '../adminKept';
import { orderedEvents } from '../sandboxes/[sandboxId]/trajectoryEvents';
import { readInventory, type SandboxInventorySnapshot } from '../sandboxes/inventorySync';

/** Every sandbox in a state. Its page goes on from the last answer and asks only what changed. */
export const sandboxInventory = adminKept(
  'sandboxes',
  (
    signal,
    state: AdminSandboxState | 'all',
    archived: boolean,
  ): Promise<SandboxInventorySnapshot> =>
    readInventory(inventoryFilters(state, archived), null, signal),
);
export function inventoryFilters(state: AdminSandboxState | 'all', archived: boolean) {
  return {
    limit: 200,
    ...(state !== 'running' ? { state } : {}),
    ...(archived ? { include_archived: true } : {}),
  };
}

/** How many of a sandbox's events a page of its history has. */
export const SANDBOX_EVENTS = 200;
/** A sandbox with its newest events. */
export const sandboxTrajectory = adminKept('sandbox', async (signal, id: string) => {
  const first = await getAdminSandboxTrajectory(id, { limit: SANDBOX_EVENTS }, signal);
  return { ...first, events: orderedEvents(first.events) };
});
