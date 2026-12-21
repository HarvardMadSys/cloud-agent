'use client';
// Sandboxes name each sandbox's host by its server, as Admin → Servers does,
// and link to that server there. A host no server claims keeps its id.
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
      } catch {
        // Names are a convenience: the host ids stay as they were.
      }
    })();
    return () => controller.abort();
  }, []);
  return names;
}

/** Where Admin → Servers opens one server's panel. */
export function serverHref(allocationId: string): string {
  return `/admin/hosts?server=${encodeURIComponent(allocationId)}`;
}

/** A sandbox's host: its server's name linking to that server, with the host id in the tooltip. */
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
