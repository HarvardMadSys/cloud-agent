'use client';

import { useEffect, useMemo, useRef, useState } from 'react';

import type { ServerName } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { computeConnections } from '../reads/servers';
import { usePartRead } from '../useAdminRead';
import { recordNames, unnamed } from './recordNames';

/** The page's own reads say so. */
const ignoreDenied = () => {};
const NONE: ReadonlySet<string> = new Set();
/** A read that is refused has neither an answer nor an error. */
const REFUSED = 'The server refused.';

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
    readingServers = false,
    readingSettings = false,
    enabled = true,
  }: {
    refreshKey?: number;
    readingServers?: boolean;
    readingSettings?: boolean;
    enabled?: boolean;
  } = {},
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
        readingServers,
        readingSettings,
      }),
    [servers, data, gone, error, readingServers, readingSettings],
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
