'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { getServerNames, type ServerName } from '@/lib/api/serverNames';

/** The server behind each host id, read once per page; empty until read or if the read fails. */
export function useServerNames(): Map<string, ServerName> {
  const [names, setNames] = useState<Map<string, ServerName>>(() => new Map());
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        const next = await getServerNames(controller.signal);
        if (next && !controller.signal.aborted) setNames(next);
      } catch {}
    })();
    return () => controller.abort();
  }, []);
  return names;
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
