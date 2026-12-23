'use client';
import Link from 'next/link';
import { useMemo } from 'react';
import { serverNames, type ServerName } from '@/lib/api/serverNames';
import { useAdminView } from './adminKept';
import { computeServers } from './reads/servers';
import { useAdminRead } from './measurements/useAdminRead';

const UNREAD = new Map<string, ServerName>();
/** The page's own reads say so. */
const ignoreDenied = () => {};

/** The server behind each host id; empty until it is read, or if it cannot be. */
export function useServerNames(): Map<string, ServerName> {
  const { data } = useAdminRead(useAdminView(computeServers), 0, ignoreDenied);
  return useMemo(() => (data ? serverNames(data) : UNREAD), [data]);
}

export function serverHref(allocationId: string): string {
  return `/admin/hosts?server=${encodeURIComponent(allocationId)}`;
}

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
      href={server ? serverHref(server.allocationId) : '/admin/hosts'}
      className={`block truncate hover:underline ${className}`}
      title={server ? `${server.name} · ${host}` : host}
    >
      {server?.name ?? host}
    </Link>
  );
}
