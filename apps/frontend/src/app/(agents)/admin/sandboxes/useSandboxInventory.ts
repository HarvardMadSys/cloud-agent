'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AdminSandboxState } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { adminChangesSeen, useAgainAfterChange } from '../adminKept';
import { inventoryFilters, sandboxInventory } from '../reads/sandboxes';
import { accessDenied } from '../shared';
import { readInventory, type SandboxInventorySnapshot } from './inventorySync';

export const REFRESH_MS = 30_000;

interface Inventory {
  /** Which list it is of: its state, and whether the removed ones are in it. */
  scope: string;
  snapshot: SandboxInventorySnapshot | null;
  error: string | null;
  loading: boolean;
}

/**
 * Reads the list when it opens and every 30 seconds while the page is shown. It starts from the
 * list kept from the last visit, if there is one, and asks only for what has changed since. After
 * a failed read the rows from before stay, with the reason.
 *
 * While it is `off` it reads nothing. Turned on, it goes on from `from`, the same list as another
 * read last brought it.
 */
export function useSandboxInventory(
  state: AdminSandboxState | 'all',
  archived: boolean,
  onDenied: () => void,
  { off = false, from = null }: { off?: boolean; from?: SandboxInventorySnapshot | null } = {},
) {
  const account = useSignedInAccount();
  const scope = off ? 'off' : `${state}:${archived}`;
  const opening = (): Inventory => ({
    scope,
    snapshot: from ?? sandboxInventory.last(account, state, archived),
    error: null,
    loading: !off,
  });
  const [held, setHeld] = useState(opening);
  // From the render that brings another list, so that no row stands under the wrong view.
  if (held.scope !== scope) setHeld(opening());
  const known = useRef<{ scope: string; snapshot: SandboxInventorySnapshot | null } | null>(null);
  const start = useRef(from);
  useEffect(() => {
    start.current = from;
  });
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  useAgainAfterChange(refresh);

  useEffect(() => {
    if (known.current?.scope !== scope)
      known.current = {
        scope,
        snapshot: start.current ?? sandboxInventory.last(account, state, archived),
      };
    if (off) return undefined;
    const update = (next: Partial<Inventory>) =>
      setHeld((current) => (current.scope === scope ? { ...current, ...next } : current));
    let left = false;
    const stop = pollWhileVisible(
      async (signal) => {
        update({ loading: true, error: null });
        try {
          const last = known.current?.snapshot ?? null;
          const seen = adminChangesSeen();
          const snapshot = await (last
            ? readInventory(inventoryFilters(state, archived), last, signal)
            : sandboxInventory.read(account, state, archived));
          if (signal.aborted) return REFRESH_MS;
          known.current = { scope, snapshot };
          update({ snapshot });
          if (last && seen === adminChangesSeen())
            sandboxInventory.keep(account, snapshot, state, archived);
        } catch (error) {
          if (signal.aborted) return REFRESH_MS;
          if (accessDenied(error)) {
            known.current = null;
            update({ snapshot: null });
            onDenied();
            return null;
          }
          update({ error: getErrorMessage(error) });
        } finally {
          if (!left) update({ loading: false });
        }
        return REFRESH_MS;
      },
      0,
      { everyReturn: true },
    );
    return () => {
      left = true;
      stop();
    };
  }, [account, revision, scope, state, archived, off, onDenied]);

  const { snapshot, error, loading } = held;
  return { snapshot, error, loading, refresh };
}
