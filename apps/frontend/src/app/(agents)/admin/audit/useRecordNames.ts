'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { Configuration } from '@/lib/api/adminConfiguration';
import { pause } from '@/lib/api/reconnect';
import type { ServerName } from '@/lib/api/serverNames';
import { serverNames } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { computeConnections, computeServers } from '../reads/servers';
import { configuration, settingsOfOneServer } from '../reads/settings';
import { useAdminRead, usePartRead } from '../useAdminRead';
import type { NamedSetting } from './changes';
import { recordNames, unnamedIn, type RecordNames } from './recordNames';

/** The page's own reads say so. */
const ignoreDenied = () => {};
const NONE: ReadonlySet<string> = new Set();
const NO_DEFINITIONS: NamedSetting[] = [];
/** A read that is refused has neither an answer nor an error. */
const REFUSED = 'The server refused.';

function definitionsIn(answer: Configuration | null): NamedSetting[] {
  if (!answer) return NO_DEFINITIONS;
  const groups = answer.pages.flatMap((page) => page.groups);
  return [...groups.flatMap(({ settings }) => settings), ...settingsOfOneServer(answer)];
}

/**
 * The names for the entries of a page: of its servers, and of the settings, cloud accounts and SSH
 * keys, which this reads. IDs without a name are read for once more, all together, since they may
 * have been added after the read before. Those still without one are gone.
 */
export function useRecordNames(
  servers: ReadonlyMap<string, ServerName>,
  entries: AdminAuditLogEntry[],
  refreshKey = 0,
) {
  const settings = useAdminRead(useAdminView(configuration), refreshKey, ignoreDenied);
  const view = useAdminView(computeConnections);
  const { data, loading, retry, ...read } = usePartRead(view, refreshKey, ignoreDenied);
  const error = read.error ?? (loading || data ? null : REFUSED);
  const [gone, setGone] = useState(NONE);
  /** What the last read was sent for. */
  const asked = useRef(NONE);
  const readingSettings = settings.loading && settings.data === null;
  const names = useMemo(
    () =>
      recordNames(servers, data?.connections ?? [], {
        gone,
        reading: error === null,
        readingSettings,
      }),
    [servers, data, gone, error, readingSettings],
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
    /** Of every setting. Without them a change still reads, by the key of what it changed. */
    definitions: useMemo(() => definitionsIn(settings.data), [settings.data]),
    data,
    /** Why an entry has an ID in the place of a name, if one has. */
    error: unnamed.length > 0 ? error : null,
    loading,
    retry,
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
