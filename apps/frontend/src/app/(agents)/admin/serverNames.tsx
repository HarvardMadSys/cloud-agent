'use client';
import Link from 'next/link';
import { useMemo } from 'react';
import { hostNames, serverNames, serversIn, type ServerName } from '@/lib/api/serverNames';
import { useAdminView } from './adminKept';
import { computeServers } from './reads/servers';
import { serverHref } from './serverName';
import { useAdminRead } from './useAdminRead';

const UNREAD = new Map<string, ServerName>();
const NO_SERVERS: ReadonlyMap<string, string> = new Map();
/** The page's own reads say so. */
const ignoreDenied = () => {};

/** What the servers are called; empty until they are read, or if they cannot be. */
export function useServers(refreshKey = 0) {
  const { data, loading } = useAdminRead(useAdminView(computeServers), refreshKey, ignoreDenied);
  return {
    /** The server behind each host id. */
    names: useMemo(() => (data ? serverNames(data) : UNREAD), [data]),
    /** Those that there are now, by the id of their host and of their lease. */
    now: useMemo(() => (data ? serversIn(data) : NO_SERVERS), [data]),
    reading: loading && data === null,
  };
}

/** The server behind each host id; empty until it is read, or if it cannot be. */
export function useServerNames(refreshKey = 0): Map<string, ServerName> {
  return useServers(refreshKey).names;
}

/** The name of every host's server; empty until they are read, or if they cannot be. */
export function useHostNames(): ReadonlyMap<string, string> {
  const { data } = useAdminRead(useAdminView(computeServers), 0, ignoreDenied);
  return useMemo(() => (data ? hostNames(data) : NO_SERVERS), [data]);
}

/** The link to a server, by its whole name: on several lines where it has not the room. */
export function HostName({
  host,
  server,
  className = '',
}: {
  host: string;
  server: ServerName | undefined;
  className?: string;
}) {
  return (
    <Link
      href={serverHref(server?.allocationId ?? host)}
      className={`block hover:underline [overflow-wrap:anywhere] ${className}`}
      title={server ? `${server.name} · ${host}` : host}
    >
      {server?.name ?? host}
    </Link>
  );
}
