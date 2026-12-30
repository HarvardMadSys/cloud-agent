'use client';

import Link from 'next/link';
import type { ReactNode } from 'react';

import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { removeComputeConnection, type ComputeConnection } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { LIST_LINK } from '../../console';
import type { ConnectionUses } from '../../reads/connections';
import { serverHref } from '../../serverName';
import { otherUses } from './connectionUses';

/** Everything that uses an account or a key, one to a line. */
function UsesList({ uses }: { uses: ConnectionUses }) {
  return (
    <ul className="space-y-1 text-sm leading-6 text-foreground">
      {otherUses(uses).map((use) => (
        <li key={use}>{use}</li>
      ))}
      {uses.servers.map(({ id, name }) => (
        <li key={id}>
          <Link href={serverHref(id)} className={LIST_LINK}>
            {name}
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** The same as a section of an account's or a key's drawer. `children` is in its place unread. */
export function UsedBy({
  uses,
  children = <p className="text-sm text-muted">Nothing</p>,
}: {
  uses?: ConnectionUses;
  children?: ReactNode;
}) {
  return (
    <section className="space-y-1">
      <h3 className="text-sm leading-6 text-secondary">Used by</h3>
      {uses ? <UsesList uses={uses} /> : children}
    </section>
  );
}

/** Asks before an account or a key goes. One that is in use says by what, and stays. */
export function RemoveConnection({
  connection,
  uses,
  onRemoved,
  onClose,
}: {
  connection: ComputeConnection;
  uses?: ConnectionUses;
  onRemoved: () => void;
  onClose: () => void;
}) {
  const { busy, error, run } = useAction();
  if (uses)
    return (
      <ConfirmDialog
        lang="en"
        title={`${connection.name} is in use`}
        cancelLabel="Close"
        onCancel={onClose}
        onConfirm={onClose}
      >
        <UsesList uses={uses} />
        {uses.servers.length > 0 && (
          <p>A server uses it until the server is removed, also after its lease has ended.</p>
        )}
      </ConfirmDialog>
    );
  return (
    <ConfirmDialog
      lang="en"
      danger
      title={`Remove ${connection.name}?`}
      confirmLabel="Remove"
      cancelLabel="Cancel"
      busy={busy !== false}
      error={error}
      onCancel={onClose}
      onConfirm={() =>
        void run(async () => {
          await removeComputeConnection(connection.id, connection.revision);
          onRemoved();
        })
      }
    >
      <p>
        {connection.provider_id === 'existing_ssh'
          ? 'Its private key is deleted here. This cannot be undone.'
          : 'Its credential is deleted here. This cannot be undone.'}
      </p>
    </ConfirmDialog>
  );
}
