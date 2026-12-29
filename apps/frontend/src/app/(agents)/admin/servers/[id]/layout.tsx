'use client';

import { useParams, usePathname } from 'next/navigation';
import type { ReactNode } from 'react';

import { useAuth } from '@/components/providers';

import { SERVERS_HREF } from '../../serverName';
import ServerPage from './ServerPage';
import { serverTab } from './tabs';

/**
 * One server's page, for each of its tabs. It is the layout that draws it, so that a tab opens
 * without reading the server again, and what is typed in one is still there after a look at
 * another.
 */
export default function AdminServerLayout({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const params = useParams<{ tab?: string[] }>();
  // From the address, which the page itself corrects when the host it names is forgotten. The
  // parameter would still be the old one. Going to another server draws another layout.
  const [part] = usePathname().slice(`${SERVERS_HREF}/`.length).split('/');
  const tab = serverTab(params?.tab);
  return (
    <>
      {tab && (
        <ServerPage key={state.user?.id ?? 'admin'} id={decodeURIComponent(part)} tab={tab} />
      )}
      {children}
    </>
  );
}
