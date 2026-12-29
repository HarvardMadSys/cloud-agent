'use client';

import { useParams } from 'next/navigation';
import type { ReactNode } from 'react';

import { useAuth } from '@/components/providers';

import ServerPage from './ServerPage';
import { serverTab } from './tabs';

/**
 * One server's page, for each of its tabs. It is the layout that draws it, so that a tab opens
 * without reading the server again, and what is typed in one is still there after a look at
 * another.
 */
export default function AdminServerLayout({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const params = useParams<{ id: string; tab?: string[] }>();
  // The router gives a part of the address as it is written there.
  const id = decodeURIComponent(params?.id ?? '');
  const tab = serverTab(params?.tab);
  return (
    <>
      {tab && <ServerPage key={`${state.user?.id ?? 'admin'}:${id}`} id={id} tab={tab} />}
      {children}
    </>
  );
}
