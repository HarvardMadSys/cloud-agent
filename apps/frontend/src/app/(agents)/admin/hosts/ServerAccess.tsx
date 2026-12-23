'use client';

import { useState } from 'react';

import {
  getComputeConnections,
  validateComputeConnection,
  type ComputeAllocation,
  type ComputeCatalog,
  type ComputeConnection,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';

import ComputeConnectionForm from './ComputeConnectionForm';
import { credentialLabel } from './ComputeCredentials';
import { buttonClass, Reasons } from './compute-ui';
import SshKeyName from './SshKeyName';
import { Notice } from '../console';

/** Providers whose provisioned nodes register their SSH host key at first boot. */
const REGISTERING_PROVIDERS = new Set(['cloudlab', 'chameleon']);

function usesRegisteredHostKey(
  allocation: ComputeAllocation,
  connection: ComputeConnection,
): boolean {
  return (
    REGISTERING_PROVIDERS.has(allocation.provider_id) &&
    allocation.ssh_connection_id === connection.id &&
    connection.provider_id === 'existing_ssh' &&
    allocation.ssh_host_key_policy === 'registration'
  );
}

export default function ServerAccess({
  allocation,
  allocations,
  catalog,
  connections,
  onSaved,
}: {
  allocation: ComputeAllocation;
  allocations: ComputeAllocation[];
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  onSaved: (connection: ComputeConnection) => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const ids = [
    ...new Set([allocation.connection_id, allocation.ssh_connection_id].filter(Boolean)),
  ];
  const saved = ids.flatMap((id) => connections.filter((connection) => connection.id === id));
  const editor = saved.find((connection) => connection.id === editing);
  const sharing = allocations.filter(
    (server) =>
      !['terminated', 'absent'].includes(server.state) &&
      [server.connection_id, server.ssh_connection_id].includes(editing),
  ).length;

  return (
    <Section level={3} title="Accounts & SSH keys" label="Server access">
      {editor ? (
        <>
          <p className="py-2 text-sm leading-6 text-secondary">
            Editing {editor.name}
            {sharing > 1 ? `. Used by ${sharing} servers; changes apply to all of them.` : '.'}
          </p>
          <ComputeConnectionForm
            key={editor.id}
            catalog={catalog}
            connection={editor}
            preserveConfiguration={usesRegisteredHostKey(allocation, editor)}
            onSaved={(connection) => {
              onSaved(connection);
              setEditing(null);
              setNotice('Access settings saved.');
            }}
            onCancel={() => setEditing(null)}
          />
        </>
      ) : (
        <div className="divide-y divide-border/60">
          {saved.map((connection) => (
            <div key={connection.id} className="space-y-2 py-3.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs text-secondary">
                    {credentialLabel(
                      connection.provider_id,
                      catalog.providers.find((provider) => provider.id === connection.provider_id)
                        ?.label,
                    )}
                  </p>
                  {connection.provider_id === 'existing_ssh' ? (
                    <SshKeyName sshKey={connection} className="mt-1" />
                  ) : (
                    <p className="mt-1 break-words text-sm font-medium text-foreground">
                      {connection.name}
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    className={buttonClass}
                    type="button"
                    disabled={!catalog.secret_store_configured || busy !== null}
                    onClick={() => {
                      setEditing(connection.id);
                      setError(null);
                      setNotice(null);
                    }}
                  >
                    Edit {connection.provider_id === 'existing_ssh' ? 'SSH key' : 'account'}
                  </button>
                  {!usesRegisteredHostKey(allocation, connection) && (
                    <button
                      className={buttonClass}
                      type="button"
                      disabled={!catalog.secret_store_configured || busy !== null}
                      onClick={async () => {
                        setBusy(connection.id);
                        setError(null);
                        setNotice(null);
                        try {
                          const result = await validateComputeConnection(connection.id);
                          onSaved(result.connection);
                          setNotice(
                            result.connection.status === 'verified'
                              ? `${connection.name} verified.`
                              : 'Check the access details below.',
                          );
                        } catch (error) {
                          setError(getErrorMessage(error));
                          // A refused credential is recorded on the account;
                          // show its new state without a page reload.
                          const fresh = await getComputeConnections()
                            .then(({ connections: all }) =>
                              all.find((item) => item.id === connection.id),
                            )
                            .catch(() => undefined);
                          if (fresh) onSaved(fresh);
                        } finally {
                          setBusy(null);
                        }
                      }}
                    >
                      {busy === connection.id ? 'Checking…' : 'Check'}
                    </button>
                  )}
                </div>
              </div>
              {usesRegisteredHostKey(allocation, connection) && (
                <p className="text-sm text-secondary">
                  This server registers its SSH host key at first boot.
                </p>
              )}
              <Reasons
                reasons={connection.blocked_reasons.filter(
                  (reason) =>
                    !usesRegisteredHostKey(allocation, connection) ||
                    reason.code !== 'connection_unverified',
                )}
              />
            </div>
          ))}
          {saved.length < ids.length && (
            <p className="py-3.5 text-sm text-secondary">
              Some access settings could not be loaded.
            </p>
          )}
          {ids.length === 0 && (
            <EmptyState className="py-3.5 text-sm">
              No saved access settings for this server.
            </EmptyState>
          )}
        </div>
      )}
      {notice && (
        <p role="status" className="mt-3 text-sm leading-6 text-secondary">
          {notice}
        </p>
      )}
      <Notice error className="my-3">
        {error}
      </Notice>
    </Section>
  );
}
