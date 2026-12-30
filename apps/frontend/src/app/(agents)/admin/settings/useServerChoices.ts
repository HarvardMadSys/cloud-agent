'use client';

import { useCallback, useMemo, useState } from 'react';

import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { placementLabel, serverInventory } from '../hosts/format';
import { computeSetups } from '../reads/connections';
import { computeConnections, computeProviders, computeServers, runnerPool } from '../reads/servers';
import { useAdminRead } from '../useAdminRead';
import type { ServerChoices } from './catalogue';

const POLL_MS = 30_000;
/** The settings' own read says so. */
const ignoreDenied = () => {};

/** What the settings can name, as it is now: servers, accounts, SSH keys and server setups. */
export function useServerChoices(): { servers: ServerChoices; readAgain: () => void } {
  const [round, setRound] = useState(0);
  const readAgain = useCallback(() => setRound((value) => value + 1), []);
  usePoll(readAgain, POLL_MS);
  const { data: read } = useAdminRead(useAdminView(runnerPool), round, ignoreDenied);
  const { data: inventory } = useAdminRead(useAdminView(computeServers), round, ignoreDenied);
  const { data: accounts } = useAdminRead(useAdminView(computeConnections), round, ignoreDenied);
  const { data: setups } = useAdminRead(useAdminView(computeSetups), round, ignoreDenied);
  const { data: catalog } = useAdminRead(useAdminView(computeProviders), round, ignoreDenied);
  const pool = read?.pool ?? null;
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
  const servers = useMemo((): ServerChoices => {
    const { names, available } = JSON.parse(said) as {
      names: [string, string][];
      available: string[] | null;
    };
    return {
      names: new Map(names),
      available,
      connections: accounts?.connections ?? null,
      setups,
      folders: Object.fromEntries(
        (catalog?.providers ?? []).flatMap(({ id, provision_storage_path: path }) =>
          path ? [[id, path]] : [],
        ),
      ),
    };
  }, [said, accounts, setups, catalog]);
  return { servers, readAgain };
}
