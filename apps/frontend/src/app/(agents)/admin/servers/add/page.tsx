'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useState } from 'react';

import { DocumentTitle } from '@/components/DocumentTitle';
import { BackLink } from '@/components/ui/BackLink';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminPage } from '../../AdminPage';
import AddComputeServer from '../../hosts/AddComputeServer';
import { ReadNotice } from '../../ReadNotice';
import { OPERATIONS_HREF, SERVERS_HREF } from '../../serverName';
import { useConnections } from '../../settings/servers/useConnections';
import { AdminRequired } from '../../shared';
import { NeededFirst } from './NeededFirst';

/** Adds a server of every kind, and makes first what one still lacks. */
export default function AddServerPage() {
  const router = useRouter();
  const connections = useConnections();
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied || connections.denied) return <AdminRequired />;
  const { data, error, stale, retry } = connections;
  return (
    <AdminPage section="servers">
      <DocumentTitle title="Add server · Admin" />
      <PageHeader title="Add server" back={<BackLink href={SERVERS_HREF}>Servers</BackLink>} />
      <ReadNotice error={error} stale={stale} onRetry={retry} />
      {data ? (
        <AddComputeServer
          catalog={data.catalog}
          connections={data.connections}
          neededFirst={(server) => (
            <NeededFirst connections={connections} onDenied={onDenied} {...server} />
          )}
          onOperation={() => router.push(OPERATIONS_HREF)}
        />
      ) : (
        !error && <LoadingLine>Loading…</LoadingLine>
      )}
    </AdminPage>
  );
}
