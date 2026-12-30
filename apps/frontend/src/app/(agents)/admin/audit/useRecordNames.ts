'use client';

import { useMemo } from 'react';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { Configuration } from '@/lib/api/adminConfiguration';
import { pause } from '@/lib/api/reconnect';
import type { ServerName } from '@/lib/api/serverNames';
import { serverNames } from '@/lib/api/serverNames';

import { useAdminSettings } from '../adminReads';
import { computeConnections, computeServers } from '../reads/servers';
import { configuration, settingsOfOneServer } from '../reads/settings';
import type { NamedSetting } from './changes';
import { connectionsOf, unnamedIn } from './entryNames';
import { recordNames, type RecordNames } from './recordNames';
import { useNamesFor } from './useNamesFor';

const NO_DEFINITIONS: NamedSetting[] = [];

function definitionsIn(answer: Configuration | null): NamedSetting[] {
  if (!answer) return NO_DEFINITIONS;
  const published = answer.pages.flatMap(({ key: page, groups }) =>
    groups.flatMap(({ settings }) => settings.map((setting) => ({ ...setting, page }))),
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
  return {
    ...useNamesFor(servers.names, ids, {
      refreshKey,
      readingServers: servers.reading,
      readingSettings,
    }),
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
