import {
  getAdminSandbox,
  getAdminSandboxes,
  getAdminSandboxHistory,
  type AdminSandboxState,
} from '@/lib/api/adminSandboxes';

import { namesRead } from '../accountNames';
import { adminKept } from '../adminKept';
import { orderedEvents } from '../sandboxes/[sandboxId]/historyEvents';
import { readInventory, type SandboxInventorySnapshot } from '../sandboxes/inventorySync';
import type { SandboxObservation } from '../sandboxes/present';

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

/** A sandbox as the newest list of this visit that has it told. Null where none does. */
export function listedSandbox(account: string | undefined, id: string): SandboxObservation | null {
  let newest: SandboxObservation | null = null;
  for (const removed of [false, true])
    for (const state of ['running', 'stopped', 'all'] as const) {
      const list = sandboxInventory.last(account, state, removed);
      const row = list?.sandboxes.find(({ sandbox }) => sandbox.id === id);
      if (row && !(newest && newest.observedAtMs >= row.observedAtMs)) newest = row;
    }
  return newest;
}

/** How many sandboxes a list has, without reading them. */
export const sandboxCount = adminKept(
  'sandbox-count',
  async (signal, state: AdminSandboxState | 'all', archived: boolean) => {
    const filters = { ...inventoryFilters(state, archived), limit: 1 };
    const { total_count, observed_at } = await getAdminSandboxes(filters, signal);
    return { count: total_count ?? 0, observedAt: observed_at };
  },
);

/** A sandbox as it is now, with its deletion's attempts. `observedAtMs` is the page's clock. */
export const sandboxDetail = adminKept('sandbox-detail', async (signal, id: string) => {
  const detail = await getAdminSandbox(id, signal);
  const observedAtMs = performance.now();
  await namesRead([detail.sandbox.user_id]);
  return { ...detail, observedAtMs };
});

/** How many of a sandbox's events a page of its history has. */
export const SANDBOX_EVENTS = 200;
/** A sandbox with its newest events. */
export const sandboxHistory = adminKept('sandbox', async (signal, id: string) => {
  const first = await getAdminSandboxHistory(id, { limit: SANDBOX_EVENTS }, signal);
  await namesRead([first.sandbox.user_id]);
  return { ...first, events: orderedEvents(first.events) };
});
