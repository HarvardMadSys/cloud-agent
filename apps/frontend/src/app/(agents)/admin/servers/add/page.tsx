'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useState } from 'react';

import { DocumentTitle } from '@/components/ui/DocumentTitle';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { BackLink } from '@/components/ui/BackLink';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { PageHeader } from '@/components/ui/PageHeader';
import type { ComputeConnection } from '@/lib/api/compute';

import { AdminPage } from '../../AdminPage';
import AddComputeServer from '../../hosts/AddComputeServer';
import { ReadNotice } from '../../ReadNotice';
import { OPERATIONS_HREF, SERVERS_HREF } from '../../serverName';
import { ConnectionDialog } from '../../settings/servers/ConnectionDialog';
import { AdminRequired } from '../../shared';
import { AccountState } from './AccountState';
import { NeededFirst } from './NeededFirst';
import { useServerChoices } from './useServerChoices';

/** Adds a server of every kind, and makes first what one still lacks. */
export default function AddServerPage() {
  const router = useRouter();
  const account = useSignedInAccount();
  const connections = useServerChoices();
  const [editing, setEditing] = useState<ComputeConnection | null>(null);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied || connections.denied) return <AdminRequired />;
  const { data, error, stale, retry, reread } = connections;
  return (
    <AdminPage section="servers">
      <DocumentTitle title="Add server · Admin" />
      <PageHeader title="Add server" back={<BackLink href={SERVERS_HREF}>Servers</BackLink>} />
      <ReadNotice error={error} stale={stale} onRetry={retry} />
      {data ? (
        <AddComputeServer
          // What one account typed is not the next one's.
          key={account}
          catalog={data.catalog}
          connections={data.connections}
          reread={reread}
          neededFirst={(server) => (
            <NeededFirst connections={connections} onDenied={onDenied} {...server} />
          )}
          accountState={(chosen) => (
            <AccountState account={chosen} connections={connections} onEdit={setEditing} />
          )}
          onOperation={() => router.push(OPERATIONS_HREF)}
        />
      ) : (
        !error && <LoadingLine>Loading…</LoadingLine>
      )}
      {editing && data && (
        <ConnectionDialog
          providers={data.catalog.providers.filter(({ id }) => id === editing.provider_id)}
          connection={editing}
          onSaved={(saved) => {
            setEditing(null);
            connections.saved(saved);
          }}
          onClose={() => setEditing(null)}
        />
      )}
    </AdminPage>
  );
}
