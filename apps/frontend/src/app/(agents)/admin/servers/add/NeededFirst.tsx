'use client';

import Link from 'next/link';
import { useCallback, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import type { ComputeProvider } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { useAdminView } from '../../adminKept';
import { SSH_KEY_SECTION, CREDENTIALS_SETUP } from '../../hosts/ComputeCredentials';
import { serverSetup, type ServerChoices } from '../../reads/connections';
import { SERVER_SETUP } from '../../settings/servers/addresses';
import { ConnectionDialog } from '../../settings/servers/ConnectionDialog';
import { FirstKey } from '../../settings/servers/FirstKey';
import {
  PrepareDialog,
  signInKey,
  unfinishedRun,
} from '../../settings/servers/setup/PrepareDialog';
import { useAdminRead } from '../../useAdminRead';
import { createEncryptionKey } from './createEncryptionKey';
import { fromAddServer } from './fromAddServer';
import type { ServerConnections } from './useServerChoices';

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

function EncryptionKey({ onAnswer }: { onAnswer: () => void }) {
  const account = useSignedInAccount();
  const { busy, error, run } = useAction();
  return (
    <Line label="Server credential key" error={error}>
      <Button
        size="sm"
        busy={busy !== false}
        onClick={() =>
          void run(async () => {
            try {
              await createEncryptionKey(account);
              toast.success('Server credential key created');
            } finally {
              // It is also refused where somebody else has made the key by now.
              onAnswer();
            }
          })
        }
      >
        Create
      </Button>
    </Line>
  );
}

function Setup({
  read: { data, error, retry },
  keysReady,
  onPrepared,
}: {
  read: SetupRead;
  keysReady: boolean;
  onPrepared: () => void;
}) {
  const account = useSignedInAccount();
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
        <Link href={fromAddServer(SERVER_SETUP)} className={buttonClass('secondary', 'sm')}>
          Open
        </Link>
      </Line>
    );
  const left = unfinishedRun(data, account);
  return (
    <>
      <Line label={left ? `${label}, not finished` : label}>
        <Button size="sm" disabled={!left && !signInKey(data)} onClick={() => setOpen(true)}>
          {left === 'resumed' ? 'Try again' : 'Prepare'}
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

const hasKey = ({ catalog, connections }: ServerChoices) =>
  connections.some(({ id }) => id === catalog.ssh_connection_id);

/**
 * The state of Server setup, which is only read while the server needs a setup, there is none and
 * one can be made.
 */
export function useMissingSetup(data: ServerChoices, observeOnly: boolean, onDenied: () => void) {
  const { secret_store_configured: storesSecrets, deployment_profiles: setups } = data.catalog;
  const wanted = !observeOnly && setups.length === 0 && storesSecrets && hasKey(data);
  const read = useAdminRead(useAdminView(serverSetup), 0, onDenied, wanted);
  return { ...read, known: !wanted || read.answered };
}

type SetupRead = ReturnType<typeof useMissingSetup>;

function missingParts(data: ServerChoices, provider: ComputeProvider, observeOnly: boolean) {
  const { catalog, connections } = data;
  const keyed = hasKey(data);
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
  setup,
}: {
  connections: ServerConnections;
  provider: ComputeProvider;
  observeOnly: boolean;
  setup: SetupRead;
}) {
  const { data, usable, saved, retry } = connections;
  const [adding, setAdding] = useState(false);
  const close = useCallback(() => setAdding(false), []);
  if (!data) return null;
  const missing = missingParts(data, provider, observeOnly);
  if (!Object.values(missing).includes(true)) return null;
  const keyLabel = 'SSH key that new servers accept';
  return (
    <>
      <Section title="Needed first">
        <ul>
          {missing.encryption && <EncryptionKey onAnswer={retry} />}
          {missing.key &&
            (usable ? (
              <FirstKey
                catalog={data.catalog}
                connections={data.connections}
                onChanged={retry}
                chooseAt={fromAddServer(`${CREDENTIALS_SETUP}#${SSH_KEY_SECTION}`)}
                row={(buttons, error) => (
                  <Line label={keyLabel} error={error}>
                    {buttons}
                  </Line>
                )}
              />
            ) : (
              <Line label={keyLabel}>
                <After>the server credential key</After>
              </Line>
            ))}
          {missing.setup && (
            <Setup
              read={setup}
              keysReady={!missing.encryption && !missing.key}
              onPrepared={retry}
            />
          )}
          {missing.account && (
            <Line label={`${provider.label} account`}>
              {usable ? (
                <Button size="sm" onClick={() => setAdding(true)}>
                  Add
                </Button>
              ) : (
                <After>the server credential key</After>
              )}
            </Line>
          )}
        </ul>
      </Section>
      {adding && (
        <ConnectionDialog
          providers={[provider]}
          onSaved={(account) => {
            close();
            saved(account);
          }}
          onClose={close}
        />
      )}
    </>
  );
}
