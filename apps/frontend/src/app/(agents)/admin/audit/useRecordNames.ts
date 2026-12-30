'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { Configuration } from '@/lib/api/adminConfiguration';
import { pause } from '@/lib/api/reconnect';
import type { ServerName } from '@/lib/api/serverNames';
import { serverNames } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { computeConnections, computeServers } from '../reads/servers';
import { configuration } from '../reads/settings';
import { useAdminRead, usePartRead } from '../useAdminRead';
import type { NamedSetting } from './changes';
import { connectionsOf, recordNames, unnamed, unnamedIn, type RecordNames } from './recordNames';

/** The page's own reads say so. */
const ignoreDenied = () => {};
const NONE: ReadonlySet<string> = new Set();
const NO_DEFINITIONS: NamedSetting[] = [];
/** A read that is refused has neither an answer nor an error. */
const REFUSED = 'The server refused.';

const definitionsIn = (answer: Configuration | null): NamedSetting[] =>
  answer?.pages.flatMap(({ groups }) => groups.flatMap(({ settings }) => settings)) ??
  NO_DEFINITIONS;

/**
 * The names of `servers`, and of the cloud accounts and SSH keys with `ids`, which this reads. IDs
 * without a name are read for once more, all together, since they may have been added after the
 * read before. Those still without one are gone.
 */
export function useNamesFor(
  servers: ReadonlyMap<string, Pick<ServerName, 'name'>>,
  /** The same array while it has the same ones. */
  ids: string[],
  {
    refreshKey = 0,
    readingSettings = false,
    enabled = true,
  }: { refreshKey?: number; readingSettings?: boolean; enabled?: boolean } = {},
) {
  const view = useAdminView(computeConnections);
  const { data, loading, retry, ...read } = usePartRead(view, refreshKey, ignoreDenied, enabled);
  const error = read.error ?? (loading || data ? null : REFUSED);
  const [gone, setGone] = useState(NONE);
  /** What the last read was sent for. */
  const asked = useRef(NONE);
  const names = useMemo(
    () =>
      recordNames(servers, data?.connections ?? [], {
        gone,
        reading: error === null,
        readingSettings,
      }),
    [servers, data, gone, error, readingSettings],
  );
  const missing = useMemo(() => unnamed(ids, names), [ids, names]);
  useEffect(() => {
    if (loading || error !== null || missing.length === 0) return;
    if (missing.every((id) => asked.current.has(id))) {
      setGone((before) => new Set([...before, ...missing]));
      return;
    }
    asked.current = new Set(missing);
    retry();
  }, [loading, error, missing, retry]);
  return {
    names,
    data,
    /** Why there is an ID in the place of a name, if there is one. */
    error: missing.length > 0 ? error : null,
    loading,
    retry,
  };
}

/** The names for the entries of a page, and what the settings are called, which this reads too. */
export function useRecordNames(
  servers: ReadonlyMap<string, ServerName>,
  entries: AdminAuditLogEntry[],
  refreshKey = 0,
) {
  const settings = useAdminRead(useAdminView(configuration), refreshKey, ignoreDenied);
  const readingSettings = settings.loading && settings.data === null;
  const ids = useMemo(() => entries.flatMap(connectionsOf), [entries]);
  return {
    ...useNamesFor(servers, ids, { refreshKey, readingSettings }),
    /** Of every setting. Without them a change still reads, by the key of what it changed. */
    definitions: useMemo(() => definitionsIn(settings.data), [settings.data]),
  };
}

/** How long an export waits for them. */
export const NAMES_WAIT_MS = 5_000;

/** The names for entries that were read by themselves. Without what cannot be read, or not soon. */
export async function readRecordNames(
  account: string | undefined,
  entries: AdminAuditLogEntry[],
  signal: AbortSignal,
): Promise<{ names: RecordNames; definitions: NamedSetting[] }> {
  const soon = <T>(read: Promise<T>) =>
    Promise.race([read.catch(() => null), pause(NAMES_WAIT_MS, signal).then(() => null)]);
  const [servers, connections, settings] = await Promise.all([
    soon(computeServers.retry(account)),
    soon(computeConnections.retry(account)),
    configuration.last(account) ?? soon(configuration.read(account)),
  ]);
  const names = recordNames(
    servers ? serverNames(servers) : new Map(),
    connections?.connections ?? [],
  );
  return {
    names: connections ? { ...names, gone: new Set(unnamedIn(entries, names)) } : names,
    definitions: definitionsIn(settings),
  };
}
