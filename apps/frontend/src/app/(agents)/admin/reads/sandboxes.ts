import {
  getAdminSandbox,
  getAdminSandboxes,
  getAdminSandboxHistory,
  type AdminSandboxState,
} from '@/lib/api/adminSandboxes';

import { adminKept } from '../adminKept';
import { orderedEvents } from '../sandboxes/[sandboxId]/historyEvents';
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

/** How many sandboxes there are in the views that the list on screen does not count. */
export const sandboxCounts = adminKept('sandbox-counts', async (signal) => {
  const count = async (state: AdminSandboxState | 'all', archived = false) => {
    const filters = { ...inventoryFilters(state, archived), limit: 1 };
    return (await getAdminSandboxes(filters, signal)).total_count ?? 0;
  };
  const [stopped, listed, all] = await Promise.all([
    count('stopped'),
    count('all'),
    count('all', true),
  ]);
  return { stopped, removed: Math.max(0, all - listed) };
});

/** A sandbox as it is now, with its deletion's attempts. `observedAtMs` is the page's clock. */
export const sandboxDetail = adminKept('sandbox-detail', async (signal, id: string) => {
  const detail = await getAdminSandbox(id, signal);
  return { ...detail, observedAtMs: performance.now() };
});

/** How many of a sandbox's events a page of its history has. */
export const SANDBOX_EVENTS = 200;
/** A sandbox with its newest events. */
export const sandboxHistory = adminKept('sandbox', async (signal, id: string) => {
  const first = await getAdminSandboxHistory(id, { limit: SANDBOX_EVENTS }, signal);
  return { ...first, events: orderedEvents(first.events) };
});
