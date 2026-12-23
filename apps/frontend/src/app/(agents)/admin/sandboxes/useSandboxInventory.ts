'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AdminSandboxState } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { adminChangesSeen, useAgainAfterChange } from '../adminKept';
import { inventoryFilters, sandboxInventory } from '../reads/sandboxes';
import { accessDenied } from '../shared';
import { readInventory, type SandboxInventorySnapshot } from './inventorySync';

const REFRESH_MS = 30_000;

interface Options {
  revision: number;
  stateFilter: AdminSandboxState | 'all';
  includeArchived: boolean;
  denied: boolean;
  denyAccess: () => void;
  autoRefreshRef: RefObject<boolean>;
  batchBusyRef: RefObject<boolean>;
  setLoading: (value: boolean) => void;
  setError: (value: string | null) => void;
  setSnapshot: (value: SandboxInventorySnapshot | null) => void;
}

/**
 * Reads the list when it opens and every 30 seconds. It starts from the list kept from the last
 * visit, if there is one, and asks only for what has changed since.
 */
export function useSandboxInventory(options: Options) {
  const account = useSignedInAccount();
  const {
    revision,
    stateFilter,
    includeArchived,
    denied,
    denyAccess,
    autoRefreshRef,
    batchBusyRef,
    setLoading,
    setError,
    setSnapshot,
  } = options;
  const cached = useRef<{ scope: string; snapshot: SandboxInventorySnapshot | null }>({
    scope: '',
    snapshot: null,
  });
  const [changes, setChanges] = useState(0);
  useAgainAfterChange(() => setChanges((value) => value + 1));
  useEffect(() => {
    if (denied) return;
    const scope = `${stateFilter}:${includeArchived}`;
    if (cached.current.scope !== scope) {
      const snapshot = sandboxInventory.last(account, stateFilter, includeArchived);
      cached.current = { scope, snapshot };
      // Without one the rows on screen stay until this list is read: after a stop, the row that was
      // open says what came of it.
      if (snapshot) setSnapshot(snapshot);
    }
    let opened = false;
    let disposed = false;
    const stop = pollWhileVisible(
      async (signal) => {
        // The list that opens is read also with auto refresh off.
        if (batchBusyRef.current || (opened && !autoRefreshRef.current)) return REFRESH_MS;
        setLoading(true);
        setError(null);
        try {
          const known = cached.current.snapshot;
          const seen = adminChangesSeen();
          const filters = inventoryFilters(stateFilter, includeArchived);
          const snapshot = await (known
            ? readInventory(filters, known, signal)
            : sandboxInventory.read(account, stateFilter, includeArchived));
          if (!signal.aborted && !batchBusyRef.current) {
            cached.current = { scope, snapshot };
            setSnapshot(snapshot);
            if (known && seen === adminChangesSeen())
              sandboxInventory.keep(account, snapshot, stateFilter, includeArchived);
          }
        } catch (error) {
          if (signal.aborted) return REFRESH_MS;
          if (accessDenied(error)) {
            cached.current.snapshot = null;
            denyAccess();
            return null;
          }
          setError(getErrorMessage(error));
        } finally {
          if (!disposed) setLoading(false);
        }
        opened ||= !signal.aborted;
        return REFRESH_MS;
      },
      0,
      { everyReturn: true },
    );
    return () => {
      disposed = true;
      stop();
    };
  }, [
    account,
    revision,
    changes,
    stateFilter,
    includeArchived,
    denied,
    denyAccess,
    autoRefreshRef,
    batchBusyRef,
    setLoading,
    setError,
    setSnapshot,
  ]);
}
