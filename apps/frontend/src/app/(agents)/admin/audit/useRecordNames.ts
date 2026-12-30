'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { ServerName } from '@/lib/api/serverNames';
import { serverNames } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { computeConnections, computeServers } from '../reads/servers';
import { usePartRead } from '../useAdminRead';
import { recordNames, unnamedIn, type RecordNames } from './recordNames';

/** The page's own reads say so. */
const ignoreDenied = () => {};
const NONE: ReadonlySet<string> = new Set();

/**
 * The names for the entries of a page: of its servers, and of cloud accounts and SSH keys, which
 * this reads. IDs without a name are read for once more, all together, since they may have been
 * added after the read before. Those still without one are gone.
 */
export function useRecordNames(
  servers: ReadonlyMap<string, ServerName>,
  entries: AdminAuditLogEntry[],
  refreshKey = 0,
) {
  const view = useAdminView(computeConnections);
  const { data, error, loading, retry } = usePartRead(view, refreshKey, ignoreDenied);
  const [gone, setGone] = useState(NONE);
  /** What the last read was sent for. */
  const asked = useRef(NONE);
  const names = useMemo(
    () => recordNames(servers, data?.connections ?? [], { gone, reading: error === null }),
    [servers, data, gone, error],
  );
  const unnamed = useMemo(() => unnamedIn(entries, names), [entries, names]);
  useEffect(() => {
    if (loading || error !== null || unnamed.length === 0) return;
    if (unnamed.every((id) => asked.current.has(id))) {
      setGone((before) => new Set([...before, ...unnamed]));
      return;
    }
    asked.current = new Set(unnamed);
    retry();
  }, [loading, error, unnamed, retry]);
  return {
    names,
    data,
    /** Why an entry has an ID in the place of a name, if one has. */
    error: unnamed.length > 0 ? error : null,
    loading,
    retry,
  };
}

/** The names for entries that were read by themselves. What cannot be read is left out. */
export async function readRecordNames(
  account: string | undefined,
  entries: AdminAuditLogEntry[],
): Promise<RecordNames> {
  const [servers, connections] = await Promise.allSettled([
    computeServers.retry(account),
    computeConnections.retry(account),
  ]);
  const hosts = servers.status === 'fulfilled' ? serverNames(servers.value) : new Map();
  if (connections.status === 'rejected') return recordNames(hosts, []);
  const names = recordNames(hosts, connections.value.connections);
  return { ...names, gone: new Set(unnamedIn(entries, names)) };
}
