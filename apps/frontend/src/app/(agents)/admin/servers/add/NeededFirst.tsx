'use client';

import Link from 'next/link';
import { useCallback, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeConnection, ComputeProvider } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { useAdminView } from '../../adminKept';
import { SSH_KEY_SECTION, CREDENTIALS_SETUP } from '../../hosts/ComputeCredentials';
import { serverSetup } from '../../reads/connections';
import { SERVER_SETUP } from '../../settings/servers/addresses';
import { ConnectionDialog, CreateKeyDialog } from '../../settings/servers/ConnectionDialog';
import {
  PrepareDialog,
  signInKey,
  unfinishedRun,
} from '../../settings/servers/setup/PrepareDialog';
import type { Connections } from '../../settings/servers/useConnections';
import { useAdminRead } from '../../useAdminRead';
import { createEncryptionKey } from './createEncryptionKey';

const SSH = 'existing_ssh';

function Line({
  label,
  error,
  children,
}: {
  label: string;
  error?: string | null;
  children: ReactNode;
}) {
  return (
    <li className="border-b border-border/60 py-2.5">
      <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <StatusText tone="warning" className="min-w-0 flex-[1_1_12rem] text-sm">
          {label}
        </StatusText>
        <span className="flex items-center gap-2">{children}</span>
      </div>
      {error ? (
        <ErrorText role="alert" className="mt-1 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </li>
  );
}

const After = ({ children }: { children: string }) => (
  <span className="text-xs text-muted">After {children}</span>
);

function EncryptionKey({ onCreated }: { onCreated: () => void }) {
  const account = useSignedInAccount();
  const { busy, error, run } = useAction();
  return (
    <Line label="Encryption key for server secrets" error={error}>
      <Button
        size="sm"
        busy={busy !== false}
        onClick={() =>
          void run(async () => {
            await createEncryptionKey(account);
            toast.success('Encryption key created');
            onCreated();
          })
        }
      >
        Create
      </Button>
    </Line>
  );
}

type Open = 'create-key' | 'add-key' | 'add-account';

function SshKey({
  connections: { data, usable, checking, refusals, check },
  onOpen,
}: {
  connections: Connections;
  onOpen: (open: Open) => void;
}) {
  const keys = data?.connections.filter(({ provider_id }) => provider_id === SSH) ?? [];
  const [only] = keys;
  const label = 'SSH key that new servers accept';
  if (!usable)
    return (
      <Line label={label}>
        <After>the encryption key</After>
      </Line>
    );
  if (keys.length > 1)
    return (
      <Line label={label}>
        <Link
          href={`${CREDENTIALS_SETUP}#${SSH_KEY_SECTION}`}
          className={buttonClass('secondary', 'sm')}
        >
          Choose
        </Link>
      </Line>
    );
  // A key that passes its check becomes the one that new servers accept.
  if (only)
    return (
      <Line label={`${label}: ${only.name}`} error={refusals[only.id]}>
        <Button size="sm" busy={checking.has(only.id)} onClick={() => check(only)}>
          Check
        </Button>
      </Line>
    );
  return (
    <Line label={label}>
      <Button size="sm" look="ghost" onClick={() => onOpen('add-key')}>
        Add mine
      </Button>
      <Button size="sm" onClick={() => onOpen('create-key')}>
        Create
      </Button>
    </Line>
  );
}

/** Its own read, which is only sent while no setup is there. */
function Setup({
  keysReady,
  onDenied,
  onPrepared,
}: {
  keysReady: boolean;
  onDenied: () => void;
  onPrepared: () => void;
}) {
  const { data, error, retry } = useAdminRead(useAdminView(serverSetup), 0, onDenied, keysReady);
  const [open, setOpen] = useState(false);
  const label = 'Server setup';
  if (!keysReady)
    return (
      <Line label={label}>
        <After>the keys</After>
      </Line>
    );
  if (!data)
    return (
      <Line label={label} error={error}>
        <Button size="sm" disabled={!error} onClick={retry}>
          {error ? 'Retry' : 'Prepare'}
        </Button>
      </Line>
    );
  const [blocked] = data.status.blocked_reasons;
  if (blocked)
    return (
      <Line label={label} error={blocked.message}>
        <Link href={SERVER_SETUP} className={buttonClass('secondary', 'sm')}>
          Open
        </Link>
      </Line>
    );
  const unfinished = unfinishedRun(data);
  return (
    <>
      <Line label={unfinished ? `${label}, not finished` : label}>
        <Button size="sm" disabled={!unfinished && !signInKey(data)} onClick={() => setOpen(true)}>
          {unfinished ? 'Try again' : 'Prepare'}
        </Button>
      </Line>
      {open && (
        <PrepareDialog
          setup={data}
          again={false}
          onDone={(prepared) => {
            setOpen(false);
            toast.success(`${prepared} ${prepared === 1 ? 'setup' : 'setups'} prepared`);
            onPrepared();
          }}
          onClose={() => {
            setOpen(false);
            // A run that failed left its state on the control plane.
            retry();
          }}
        />
      )}
    </>
  );
}

function missingParts(
  { catalog, connections }: NonNullable<Connections['data']>,
  provider: ComputeProvider,
  observeOnly: boolean,
) {
  const keyed = connections.some(({ id }) => id === catalog.ssh_connection_id);
  return {
    encryption: !catalog.secret_store_configured,
    // What is only listed is never signed in to.
    key: !keyed && !observeOnly,
    setup: catalog.deployment_profiles.length === 0 && !observeOnly,
    account:
      provider.id !== SSH && !connections.some(({ provider_id }) => provider_id === provider.id),
  };
}

/** What this kind of server lacks, each with the button that makes it. */
export function NeededFirst({
  connections,
  provider,
  observeOnly,
  onDenied,
}: {
  connections: Connections;
  provider: ComputeProvider;
  observeOnly: boolean;
  onDenied: () => void;
}) {
  const { data, usable, saved, retry } = connections;
  const [open, setOpen] = useState<Open | null>(null);
  const close = useCallback(() => setOpen(null), []);
  if (!data) return null;
  const { catalog } = data;
  const missing = missingParts(data, provider, observeOnly);
  if (!Object.values(missing).includes(true)) return null;

  const ssh = catalog.providers.find(({ id }) => id === SSH);
  const keep = (connection: ComputeConnection) => {
    close();
    saved(connection);
  };
  const adding = open === 'add-account' ? provider : open === 'add-key' ? ssh : undefined;
  return (
    <>
      <Section title="Needed first">
        <ul>
          {missing.encryption && <EncryptionKey onCreated={retry} />}
          {missing.key && <SshKey connections={connections} onOpen={setOpen} />}
          {missing.setup && (
            <Setup
              keysReady={!missing.encryption && !missing.key}
              onDenied={onDenied}
              onPrepared={retry}
            />
          )}
          {missing.account && (
            <Line label={`${provider.label} account`}>
              {usable ? (
                <Button size="sm" onClick={() => setOpen('add-account')}>
                  Add
                </Button>
              ) : (
                <After>the encryption key</After>
              )}
            </Line>
          )}
        </ul>
      </Section>
      {adding && <ConnectionDialog providers={[adding]} onSaved={keep} onClose={close} />}
      {open === 'create-key' && (
        <CreateKeyDialog
          names={data.connections.map(({ name }) => name)}
          onSaved={keep}
          onClose={close}
        />
      )}
    </>
  );
}
