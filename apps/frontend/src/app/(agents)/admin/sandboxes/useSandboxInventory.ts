'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { AdminSandboxState } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { adminChangesSeen, useAgainAfterChange } from '../adminKept';
import { inventoryFilters, sandboxInventory } from '../reads/sandboxes';
import { accessDenied } from '../shared';
import { readInventory, type SandboxInventorySnapshot } from './inventorySync';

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
    let disposed = false;
    let accessRevoked = false;
    let request: AbortController | null = null;

    function unavailable() {
      return Boolean(
        request || accessRevoked || disposed || batchBusyRef.current || document.hidden,
      );
    }

    async function load() {
      if (unavailable()) return;
      const controller = new AbortController();
      request = controller;
      setLoading(true);
      setError(null);
      try {
        const known = cached.current.snapshot;
        const seen = adminChangesSeen();
        const filters = inventoryFilters(stateFilter, includeArchived);
        const snapshot = await (known
          ? readInventory(filters, known, controller.signal)
          : sandboxInventory.read(account, stateFilter, includeArchived));
        if (!disposed && !controller.signal.aborted && !batchBusyRef.current) {
          cached.current = { scope, snapshot };
          setSnapshot(snapshot);
          if (known && seen === adminChangesSeen())
            sandboxInventory.keep(account, snapshot, stateFilter, includeArchived);
        }
      } catch (error) {
        if (disposed || controller.signal.aborted) return;
        if (accessDenied(error)) {
          accessRevoked = true;
          cached.current.snapshot = null;
          denyAccess();
        } else setError(getErrorMessage(error));
      } finally {
        if (!disposed) setLoading(false);
        request = null;
      }
    }

    function visibilityChanged() {
      if (document.hidden) request?.abort();
      else if (autoRefreshRef.current) void load();
    }
    void load();
    const timer = setInterval(() => {
      if (autoRefreshRef.current && !document.hidden) void load();
    }, 30_000);
    document.addEventListener('visibilitychange', visibilityChanged);
    return () => {
      disposed = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visibilityChanged);
      request?.abort();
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
