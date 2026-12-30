'use client';

import { useEffect, useMemo, useState } from 'react';

import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { placementLabel, serverInventory } from '../hosts/format';
import { computeServers, runnerPool, type RunnerPoolRead } from '../reads/servers';
import { useAdminRead } from '../useAdminRead';
import type { ServerChoices } from './catalogue';

const POLL_MS = 30_000;
/** The settings' own read says so. */
const ignoreDenied = () => {};

/**
 * How many servers the console counts, null until that is known. Which of them it does is much code
 * for one number, so that loads after the settings. Without it, or where what the console has
 * created cannot be read, it is how many report in.
 */
function useServerCount(
  read: RunnerPoolRead | null,
  inventory: ComputeServerSnapshot | null,
  inventoryFailed: boolean,
): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    if (!read || (!inventory && !inventoryFailed)) return undefined;
    let over = false;
    const take = (servers: number) => {
      if (!over) setCount(servers);
    };
    const reporting = read.pool.hosts.length;
    if (!inventory) take(reporting);
    else
      import('../overview/servers').then(
        ({ overviewServers }) => take(overviewServers(inventory, read).list.length),
        () => take(reporting),
      );
    return () => {
      over = true;
    };
  }, [read, inventory, inventoryFailed]);
  return count;
}

/** The servers' names, and which of them can take a new sandbox now. */
export function useServerChoices(): ServerChoices {
  const [round, setRound] = useState(0);
  usePoll(() => setRound((value) => value + 1), POLL_MS);
  const { data: read, answered } = useAdminRead(useAdminView(runnerPool), round, ignoreDenied);
  const inventoryRead = useAdminRead(useAdminView(computeServers), round, ignoreDenied);
  const { data: inventory } = inventoryRead;
  const pool = read?.pool ?? null;
  const counted = useServerCount(read, inventory, inventoryRead.answered && !inventory);
  const count = answered && !read ? undefined : counted;
  // The same until a name or a place changes, and not with every heartbeat.
  const said = JSON.stringify(
    useMemo(() => {
      if (!pool) return { names: [], available: null };
      const { hosts, execution_profile: profile } = pool;
      const servers = serverInventory(hosts, profile);
      const available = hosts.filter(
        (host) =>
          inventory?.hosts.find((one) => one.host === host.host)?.allows_new_groups !== false &&
          host.enrolled &&
          host.status === 'online' &&
          (profile === 'trusted-v1' || host.sandbox_runtime === 'io.containerd.kata.v2'),
      );
      return {
        names: hosts.map(({ host }) => [host, placementLabel(host, servers, inventory)]),
        available: available.map(({ host }) => host),
      };
    }, [pool, inventory]),
  );
  return useMemo(() => {
    const { names, available } = JSON.parse(said) as {
      names: [string, string][];
      available: string[] | null;
    };
    return { names: new Map(names), available, count };
  }, [said, count]);
}
