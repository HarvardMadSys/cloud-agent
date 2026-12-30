'use client';

import { useMemo } from 'react';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { Configuration } from '@/lib/api/adminConfiguration';
import { pause } from '@/lib/api/reconnect';
import type { ServerName } from '@/lib/api/serverNames';
import { serverNames } from '@/lib/api/serverNames';

import { useAdminSettings } from '../adminReads';
import { useAdminView } from '../adminKept';
import { computeConnections, computeServers, computeSetups } from '../reads/servers';
import { configuration, settingsOfOneServer } from '../reads/settings';
import { usePartRead } from '../useAdminRead';
import type { NamedSetting } from './changes';
import { connectionsOf, listsSetups, unnamedIn } from './entryNames';
import { recordNames, withSetups, type RecordNames } from './recordNames';
import { useNamesFor } from './useNamesFor';

const NO_DEFINITIONS: NamedSetting[] = [];
/** The page's own reads say so. */
const ignoreDenied = () => {};

function definitionsIn(answer: Configuration | null): NamedSetting[] {
  if (!answer) return NO_DEFINITIONS;
  const published = answer.pages.flatMap(({ key: page, groups }) =>
    groups.flatMap(({ title: group, settings }) =>
      settings.map((setting) => ({ ...setting, page, group })),
    ),
  );
  return [...published, ...settingsOfOneServer(answer)];
}

/** The names for the entries of a page, and what the settings are called, which this reads too. */
export function useRecordNames(
  /** `reading` is whether there are none yet because they are still read. */
  servers: { names: ReadonlyMap<string, ServerName>; reading: boolean },
  entries: AdminAuditLogEntry[],
  refreshKey = 0,
) {
  const settings = useAdminSettings();
  const readingSettings = settings.loading && settings.data === null;
  const ids = useMemo(() => entries.flatMap(connectionsOf), [entries]);
  const { names, ...named } = useNamesFor(servers.names, ids, {
    refreshKey,
    readingServers: servers.reading,
    readingSettings,
  });
  // Where they cannot be read, the entry has their IDs.
  const setups = usePartRead(
    useAdminView(computeSetups),
    refreshKey,
    ignoreDenied,
    useMemo(() => entries.some(listsSetups), [entries]),
  );
  const readingSetups = setups.loading && setups.data === null;
  return {
    ...named,
    names: useMemo(
      () => withSetups(names, setups.data, readingSetups),
      [names, setups.data, readingSetups],
    ),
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
  const [servers, connections, settings, setups] = await Promise.all([
    soon(computeServers.retry(account)),
    soon(computeConnections.retry(account)),
    configuration.last(account) ?? soon(configuration.read(account)),
    entries.some(listsSetups) ? soon(computeSetups.read(account)) : null,
  ]);
  const names = withSetups(
    recordNames(servers ? serverNames(servers) : new Map(), connections?.connections ?? []),
    setups,
  );
  return {
    names: connections ? { ...names, gone: new Set(unnamedIn(entries, names)) } : names,
    definitions: definitionsIn(settings),
  };
}
