'use client';

import { useRouter } from 'next/navigation';
import { useEffect } from 'react';

import { SERVERS_HREF, serverHref } from '../serverName';

/** `part` of an address, a query or a fragment, without the server it names. */
function takeServer(part: string): { server: string | null; rest: string } {
  const params = new URLSearchParams(part.slice(1));
  const server = params.get('server');
  if (!server) return { server: null, rest: part };
  params.delete('server');
  const rest = params.toString();
  return { server, rest: rest && `${part[0]}${rest}` };
}

/**
 * The address the Servers section had before `/admin/servers`: bookmarks and saved links still
 * name it. The redirect runs in the browser because the fragment never reaches the server.
 */
export default function AdminHostsPage() {
  const router = useRouter();
  useEffect(() => {
    const query = takeServer(window.location.search);
    const fragment = takeServer(window.location.hash);
    const server = query.server ?? fragment.server;
    router.replace(`${server ? serverHref(server) : SERVERS_HREF}${query.rest}${fragment.rest}`);
  }, [router]);
  return null;
}
