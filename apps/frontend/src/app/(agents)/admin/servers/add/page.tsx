'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useState } from 'react';

import { DocumentTitle } from '@/components/ui/DocumentTitle';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { BackLink } from '@/components/ui/BackLink';
import { useDrawn } from '@/components/ui/BelowRead';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { PageHeader } from '@/components/ui/PageHeader';
import type { ComputeConnection } from '@/lib/api/compute';

import { AdminPage } from '../../AdminPage';
import AddComputeServer from '../../hosts/AddComputeServer';
import type { ServerChoices } from '../../reads/connections';
import { ReadNotice } from '../../ReadNotice';
import { OPERATIONS_HREF, SERVERS_HREF } from '../../serverName';
import { ConnectionDialog } from '../../settings/servers/ConnectionDialog';
import { AdminRequired } from '../../shared';
import { AccountState } from './AccountState';
import { NeededFirst, useMissingSetup } from './NeededFirst';
import { keptDraft } from './serverDraft';
import { useServerChoices, type ServerConnections } from './useServerChoices';

const LOADING = <LoadingLine>Loading…</LoadingLine>;

/**
 * The form under what a server still lacks, which takes lines of its own. Both are drawn once it is
 * known, so that the form is not pushed down.
 */
function ServerForm({
  data,
  connections,
  onEdit,
  onDenied,
}: {
  data: ServerChoices;
  connections: ServerConnections;
  onEdit: (account: ComputeConnection) => void;
  onDenied: () => void;
}) {
  const router = useRouter();
  const account = useSignedInAccount();
  const [observeOnly, setObserveOnly] = useState(() => keptDraft(account).observeOnly);
  const setup = useMissingSetup(data, observeOnly, onDenied);
  const drawn = useDrawn(setup.known);
  return (
    <>
      {!drawn && LOADING}
      <div hidden={!drawn}>
        <AddComputeServer
          catalog={data.catalog}
          connections={data.connections}
          reread={connections.reread}
          neededFirst={(server) => (
            <NeededFirst connections={connections} setup={setup} {...server} />
          )}
          accountState={(chosen) => (
            <AccountState account={chosen} connections={connections} onEdit={onEdit} />
          )}
          onObserveOnly={setObserveOnly}
          onOperation={() => router.push(OPERATIONS_HREF)}
        />
      </div>
    </>
  );
}

/** Adds a server of every kind, and makes first what one still lacks. */
export default function AddServerPage() {
  const account = useSignedInAccount();
  const connections = useServerChoices();
  const [editing, setEditing] = useState<ComputeConnection | null>(null);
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
        // What one account typed is not the next one's.
        <ServerForm key={account} {...{ data, connections, onDenied }} onEdit={setEditing} />
      ) : (
        !error && LOADING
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
