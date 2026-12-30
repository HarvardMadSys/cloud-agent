import { useEffect, useRef } from 'react';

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
  const servers = inventory.inventory && withPool(inventory.inventory, pool.hosts);
  const groups = pool.pool === null ? undefined : pool.servers;
  let server: OneServer | null = null;
  for (const name of namesOf(id, before.current, pool.hosts))
    server ??= findServer(name, servers, groups);
  useEffect(() => {
    before.current = server ?? before.current;
  });
  return server;
}
