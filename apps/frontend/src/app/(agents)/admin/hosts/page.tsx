'use client';

import { useRouter } from 'next/navigation';
import { useEffect } from 'react';

import { SERVERS_HREF } from '../serverName';

/**
 * The address the Servers section had before `/admin/servers`: bookmarks and saved links still
 * name it. The redirect runs in the browser because the fragment never reaches the server.
 */
export default function AdminHostsPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace(`${SERVERS_HREF}${window.location.search}${window.location.hash}`);
  }, [router]);
  return null;
}
