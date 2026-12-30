import { useEffect, useMemo, useRef } from 'react';

import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { withPool } from '../../hosts/hostState';
import { findServer, namesOf, type OneServer } from './oneServer';

/** The server that `id` names, or that it named when the page last showed it. */
export function useServer(
  id: string,
  pool: RunnerPool,
  inventory: ServerInventory,
): OneServer | null {
  const before = useRef<OneServer | null>(null);
  const { hosts } = pool;
  const { inventory: read } = inventory;
  const groups = pool.pool === null ? undefined : pool.servers;
  // The same object until something is read, for what is worked out from it.
  const server = useMemo(() => {
    const servers = read && withPool(read, hosts);
    let found: OneServer | null = null;
    for (const name of namesOf(id, before.current, hosts))
      found ??= findServer(name, servers, groups);
    return found;
  }, [id, read, hosts, groups]);
  useEffect(() => {
    before.current = server ?? before.current;
  });
  return server;
}
