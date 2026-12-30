'use client';
import Link from 'next/link';
import { useMemo } from 'react';
import {
  hostServers,
  serverNames,
  serversIn,
  type HostServer,
  type ServerName,
} from '@/lib/api/serverNames';
import { useAdminView } from './adminKept';
import { computeServers } from './reads/servers';
import { serverHref } from './serverName';
import { useAdminRead } from './useAdminRead';

const UNREAD = new Map<string, ServerName>();
const NO_HOSTS: ReadonlyMap<string, HostServer> = new Map();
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

/** The server of every host; empty until they are read, or if they cannot be. */
export function useHostServers(): ReadonlyMap<string, HostServer> {
  const { data } = useAdminRead(useAdminView(computeServers), 0, ignoreDenied);
  return useMemo(() => (data ? hostServers(data) : NO_HOSTS), [data]);
}

/** The names alone. */
export function useHostNames(): ReadonlyMap<string, string> {
  const servers = useHostServers();
  return useMemo(() => new Map([...servers].map(([host, { name }]) => [host, name])), [servers]);
}

/** The names, each with the host ID where two hosts have the same, to choose one by. */
export function useDistinctNames(): ReadonlyMap<string, string> {
  const servers = useHostNames();
  return useMemo(() => {
    const names = [...servers.values()];
    const isTwice = (name: string) => names.indexOf(name) !== names.lastIndexOf(name);
    return new Map(
      [...servers].map(([host, name]) => [host, isTwice(name) ? `${name} · ${host}` : name]),
    );
  }, [servers]);
}

/** The link to a server, by its whole name: on several lines where it has not the room. */
export function HostName({
  host,
  server,
  className = '',
}: {
  host: string;
  server: HostServer | undefined;
  className?: string;
}) {
  return (
    <Link
      href={serverHref(server?.allocationId ?? host)}
      className={`block hover:underline [overflow-wrap:anywhere] ${className}`}
      title={server && server.name !== host ? `${server.name} · ${host}` : host}
    >
      {server?.name ?? host}
    </Link>
  );
}
