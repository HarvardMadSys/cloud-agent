'use client';
import Link from 'next/link';
import { useMemo } from 'react';
import { serverNames, type ServerName } from '@/lib/api/serverNames';
import { useAdminView } from './adminKept';
import { computeServers } from './reads/servers';
import { serverHref } from './serverName';
import { useAdminRead } from './useAdminRead';

const UNREAD = new Map<string, ServerName>();
/** The page's own reads say so. */
const ignoreDenied = () => {};

/** The server behind each host id; empty until it is read, or if it cannot be. */
export function useServerNames(refreshKey = 0): Map<string, ServerName> {
  const { data } = useAdminRead(useAdminView(computeServers), refreshKey, ignoreDenied);
  return useMemo(() => (data ? serverNames(data) : UNREAD), [data]);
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
