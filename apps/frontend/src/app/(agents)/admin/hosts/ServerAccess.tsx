'use client';

import { useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import {
  SETTING_FIELD_ROW,
  SETTING_ROW_BOX,
} from '@/components/features/admin/values/SettingRowsOutline';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import {
  getComputeConnections,
  validateComputeConnection,
  type ComputeAllocation,
  type ComputeCatalog,
  type ComputeConnection,
} from '@/lib/api/compute';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { ConnectionDialog } from '../settings/servers/ConnectionDialog';
import { ConnectionState } from '../settings/servers/ConnectionState';
import { AT_RULE } from '../settings/SubjectGroups';
import { credentialLabel } from './ComputeCredentials';
import { addressOf } from './format';
import SshKeyName from './SshKeyName';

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

/** Checks an account or a key, and keeps which are being checked and why one failed. */
function useChecks(onSaved: (connection: ComputeConnection) => void) {
  const mounted = useMountedRef();
  const [checking, setChecking] = useState<ReadonlySet<string>>(new Set());
  const [refusals, setRefusals] = useState<Record<string, string>>({});

  async function check({ id, name }: ComputeConnection) {
    setRefusals(({ [id]: _, ...others }) => others);
    setChecking((ids) => new Set(ids).add(id));
    try {
      const { connection } = await validateComputeConnection(id);
      if (!mounted.current) return;
      onSaved(connection);
      if (connection.status === 'verified') toast.success(`${name} works`);
    } catch (cause) {
      // A refused credential is recorded on the account, which shows its new state then.
      const fresh = await getComputeConnections()
        .then(({ connections }) => connections.find((item) => item.id === id))
        .catch(() => undefined);
      if (!mounted.current) return;
      if (fresh) onSaved(fresh);
      setRefusals((all) => ({ ...all, [id]: getErrorMessage(cause) }));
    } finally {
      if (mounted.current) setChecking((ids) => new Set([...ids].filter((other) => other !== id)));
    }
  }
  return { checking, refusals, check };
}

const ENDED = ['terminated', 'absent'];

/** How many servers use an account or a key, where a change of it is one for others too. */
function sharedBy({ id }: ComputeConnection, allocations: ComputeAllocation[]) {
  const servers = allocations.filter(
    ({ state, connection_id, ssh_connection_id }) =>
      !ENDED.includes(state) && [connection_id, ssh_connection_id].includes(id),
  ).length;
  return servers > 1 ? `Used by ${servers} servers. Changes apply to all of them.` : undefined;
}

/** A row as those of the settings over it: what it is, and at its right what there is. */
function AccessRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={`text-sm ${SETTING_ROW_BOX} ${SETTING_FIELD_ROW}`}>
      <dt className="self-start pt-1.5 font-medium leading-5 max-[899px]:pt-0">{label}</dt>
      <dd className="min-w-0">{children}</dd>
    </div>
  );
}

/** What the control plane signs in to a server with, and where. */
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
  const [editing, setEditing] = useState<ComputeConnection | null>(null);
  const { checking, refusals, check } = useChecks(onSaved);
  const usable = catalog.secret_store_configured;
  const several = allocation.nodes.length > 1;
  const ids = [
    ...new Set([allocation.connection_id, allocation.ssh_connection_id].filter(Boolean)),
  ];
  const saved = ids.flatMap((id) => connections.filter((connection) => connection.id === id));
  const provider = editing && catalog.providers.find(({ id }) => id === editing.provider_id);

  return (
    <Section title="Sign-in to this server">
      <dl className={AT_RULE}>
        {saved.map((connection) => {
          const ssh = connection.provider_id === 'existing_ssh';
          const registered = usesRegisteredHostKey(allocation, connection);
          const kind = ssh ? 'SSH key' : 'account';
          const { label } = catalog.providers.find(({ id }) => id === connection.provider_id) ?? {};
          return (
            <AccessRow key={connection.id} label={credentialLabel(connection.provider_id, label)}>
              <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
                <div className="min-w-0 flex-1 basis-40 py-1.5">
                  {ssh ? (
                    <SshKeyName sshKey={connection} />
                  ) : (
                    <p className="break-words font-medium leading-5">{connection.name}</p>
                  )}
                  <div className="mt-0.5 text-xs leading-5">
                    {registered ? (
                      <RegisteredKey connection={connection} />
                    ) : (
                      <ConnectionState
                        connection={connection}
                        checking={checking}
                        refusals={refusals}
                      />
                    )}
                  </div>
                </div>
                <div className="flex shrink-0 gap-2">
                  {registered ? null : (
                    <Button
                      size="sm"
                      disabled={!usable}
                      busy={checking.has(connection.id)}
                      aria-label={`Check ${kind}`}
                      onClick={() => void check(connection)}
                    >
                      Check
                    </Button>
                  )}
                  <Button
                    size="sm"
                    disabled={!usable}
                    held={checking.has(connection.id)}
                    aria-label={`Edit ${kind}`}
                    onClick={() => setEditing(connection)}
                  >
                    Edit
                  </Button>
                </div>
              </div>
            </AccessRow>
          );
        })}
        {allocation.nodes.filter(addressOf).map((node) => (
          <AccessRow key={node.id} label={several ? `Address of ${node.name}` : 'Address'}>
            <span className="block py-1.5 font-mono text-[13px] leading-5 [overflow-wrap:anywhere]">
              {addressOf(node)}
            </span>
          </AccessRow>
        ))}
      </dl>
      {saved.length < ids.length ? (
        <p className="py-3 text-sm text-secondary">Some access settings could not be loaded.</p>
      ) : null}
      {ids.length ? null : (
        <EmptyState className="py-3 text-sm">No saved access settings for this server.</EmptyState>
      )}
      {editing && provider ? (
        <ConnectionDialog
          providers={[provider]}
          connection={editing}
          description={sharedBy(editing, allocations)}
          keepsConfiguration={usesRegisteredHostKey(allocation, editing)}
          onSaved={(connection) => {
            setEditing(null);
            onSaved(connection);
            if (usesRegisteredHostKey(allocation, connection))
              toast.success(`${connection.name} saved`);
            // Checked at once, so that why it does not work shows here.
            else void check(connection);
          }}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </Section>
  );
}

/** A key that needs no check here: its server says which host key it has. */
function RegisteredKey({ connection: { blocked_reasons } }: { connection: ComputeConnection }) {
  return (
    <>
      <p className="text-secondary">This server registers its SSH host key at first boot.</p>
      {blocked_reasons
        .filter(({ code }) => code !== 'connection_unverified')
        .map(({ code, message }) => (
          <p key={code} className="text-status-warning">
            {message}
          </p>
        ))}
    </>
  );
}
