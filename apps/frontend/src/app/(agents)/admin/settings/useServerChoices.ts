'use client';

import { useEffect, useMemo, useState } from 'react';

import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { placementLabel, serverInventory } from '../hosts/format';
import { computeServers, runnerPool } from '../reads/servers';
import { useAdminRead } from '../useAdminRead';
import type { ServerChoices } from './catalogue';

const POLL_MS = 30_000;
/** The settings' own read says so. */
const ignoreDenied = () => {};
/** The next read of the servers tries again. */
const ignoreFailure = () => {};

/** The servers' names, and which of them can take a new sandbox now. */
export function useServerChoices(): ServerChoices {
  const [round, setRound] = useState(0);
  usePoll(() => setRound((value) => value + 1), POLL_MS);
  const { data: read } = useAdminRead(useAdminView(runnerPool), round, ignoreDenied);
  const { data: inventory } = useAdminRead(useAdminView(computeServers), round, ignoreDenied);
  const pool = read?.pool ?? null;
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    if (!read || !inventory) return undefined;
    let over = false;
    // Which of them the console counts is much code for one number, so it loads after the settings.
    import('../overview/servers').then(({ overviewServers }) => {
      if (!over) setCount(overviewServers(inventory, read).list.length);
    }, ignoreFailure);
    return () => {
      over = true;
    };
  }, [read, inventory]);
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
