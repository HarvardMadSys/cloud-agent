'use client';

import { useCallback, useMemo, useState } from 'react';

import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import type { PoolRead } from '../hosts/AutoscalingDrawer';
import { placementLabel, serverInventory } from '../hosts/format';
import { computeSetups } from '../reads/connections';
import {
  autoScaling,
  computeConnections,
  computeProviders,
  computeServers,
  runnerPool,
} from '../reads/servers';
import { usePartRead } from '../useAdminRead';
import { listed, type ServerChoices } from './catalogue';

const POLL_MS = 30_000;
/** The settings' own read says so. */
const ignoreDenied = () => {};

/** What could not be read, and why: the settings that name one of these show its ID. */
export interface Unread {
  /** `accounts`, by what a setting refers to. */
  what: Partial<Record<'server' | 'account' | 'ssh-key' | 'server-setup', string>>;
  retry: () => void;
}

/** Why what the settings `refer` to cannot be named, one line for each reason. */
export function unreadInWords({ what }: Unread, refer: ReadonlySet<string>): string | null {
  const names = {
    account: 'accounts',
    'ssh-key': 'SSH keys',
    'server-setup': 'server setups',
    server: 'servers',
  } as const;
  const reasons = new Map<string, string[]>();
  for (const [of, name] of Object.entries(names)) {
    const reason = refer.has(of) ? what[of as keyof typeof names] : undefined;
    if (reason) reasons.set(reason, [...(reasons.get(reason) ?? []), name]);
  }
  const said = [...reasons].map(
    ([reason, some]) => `Could not read the ${listed(some)}: ${reason}`,
  );
  return said.length ? said.join(' ') : null;
}

interface NamedServers {
  servers: ServerChoices;
  /** The auto-scaling pool as it is now, not its settings. */
  pool: PoolRead;
  unread: Unread;
  readAgain: () => void;
}

/**
 * What the settings can name, as it is now: servers, accounts, SSH keys and server setups. The pool
 * is read only `withPool`, where a setting of it is on screen.
 */
export function useServerChoices(withPool: boolean): NamedServers {
  const [round, setRound] = useState(0);
  const readAgain = useCallback(() => setRound((value) => value + 1), []);
  usePoll(readAgain, POLL_MS);
  const hosts = usePartRead(useAdminView(runnerPool), round, ignoreDenied);
  const { data: inventory } = usePartRead(useAdminView(computeServers), round, ignoreDenied);
  const accounts = usePartRead(useAdminView(computeConnections), round, ignoreDenied);
  const setups = usePartRead(useAdminView(computeSetups), round, ignoreDenied);
  const { data: catalog } = usePartRead(useAdminView(computeProviders), round, ignoreDenied);
  const autoscaling = usePartRead(useAdminView(autoScaling), round, ignoreDenied, withPool);
  const members = autoscaling.data?.members;
  // As the control plane has it when it saves another provider.
  const poolInUse = members
    ? members.some(({ state, ended }) => state !== 'released' && !ended)
    : null;
  const pool = hosts.data?.pool ?? null;
  // The same until a name or a place changes, and not with every heartbeat.
  const said = JSON.stringify(
    useMemo(() => {
      if (!pool) return { names: [], available: null };
      const { hosts: some, execution_profile: profile } = pool;
      const servers = serverInventory(some, profile);
      const available = some.filter(
        (host) =>
          inventory?.hosts.find((one) => one.host === host.host)?.allows_new_groups !== false &&
          host.enrolled &&
          host.status === 'online' &&
          (profile === 'trusted-v1' || host.sandbox_runtime === 'io.containerd.kata.v2'),
      );
      return {
        names: some.map(({ host }) => [host, placementLabel(host, servers, inventory)]),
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
      connections: accounts.data?.connections ?? null,
      setups: setups.data,
      providers: catalog?.providers.map(({ id }) => id) ?? null,
      keepsCredentials: catalog?.secret_store_configured,
      poolInUse,
      folders: Object.fromEntries(
        (catalog?.providers ?? []).flatMap(({ id, provision_storage_path: path }) =>
          path ? [[id, path]] : [],
        ),
      ),
    };
  }, [said, accounts.data, setups.data, catalog, poolInUse]);
  const why = ({ error }: { error: string | null }) => error ?? undefined;
  const what = {
    server: why(hosts),
    account: why(accounts),
    'ssh-key': why(accounts),
    'server-setup': why(setups),
  };
  return { servers, pool: autoscaling, unread: { what, retry: readAgain }, readAgain };
}
