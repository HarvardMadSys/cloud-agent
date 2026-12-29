'use client';

import Link from 'next/link';
import { useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import {
  setComputeSshKey,
  validateComputeConnection,
  type ComputeCatalog,
  type ComputeConnection,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { CREDENTIALS_SETUP, SSH_KEY_SECTION } from '../../hosts/ComputeCredentials';
import { computeConnections, computeProviders } from '../../reads/servers';
import { ConnectionDialog, CreateKeyDialog } from './ConnectionDialog';

const SSH = 'existing_ssh';

/** Makes this key the one that new servers accept, unless somebody has chosen one by now. */
async function chooseIfNone(
  account: string | undefined,
  { id, name }: ComputeConnection,
): Promise<string> {
  const [{ ssh_connection_id: chosen }, { connections }] = await Promise.all([
    computeProviders.reread(account),
    computeConnections.reread(account),
  ]);
  if (chosen && chosen !== id) {
    const other = connections.find((key) => key.id === chosen)?.name ?? 'another key';
    return `${name} works. New servers use ${other}, which was chosen first.`;
  }
  if (!chosen) await setComputeSshKey(id);
  return `New servers use ${name}`;
}

/**
 * Gives new servers the SSH key they accept, while there is none: one made or added here, the only
 * one saved, or one of several, which the settings choose. It has to pass its check first.
 */
export function FirstKey({
  catalog,
  connections,
  onChanged,
  chooseAt = `${CREDENTIALS_SETUP}#${SSH_KEY_SECTION}`,
  row,
}: {
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
  /** Read them again. */
  onChanged: () => void;
  /** The setting that chooses one of several. */
  chooseAt?: string;
  /** Its line on the page: the buttons, and why the last try failed. */
  row: (buttons: ReactNode, error: string | null) => ReactNode;
}) {
  const account = useSignedInAccount();
  const { busy, error, run } = useAction();
  const [open, setOpen] = useState<'create' | 'add' | null>(null);
  const close = () => setOpen(null);
  const sending = busy !== false;
  const usable = catalog.secret_store_configured;
  const ssh = catalog.providers.filter(({ id }) => id === SSH);
  const keys = connections.filter(({ provider_id }) => provider_id === SSH);

  const take = (key: ComputeConnection) => {
    close();
    void run(async () => {
      try {
        await validateComputeConnection(key.id);
        toast.success(await chooseIfNone(account, key));
      } finally {
        onChanged();
      }
    });
  };

  let buttons: ReactNode;
  if (keys.length > 1)
    buttons = (
      <Link href={chooseAt} className={buttonClass('secondary', 'sm')}>
        Choose a key
      </Link>
    );
  else if (keys.length === 1)
    buttons = (
      <Button size="sm" busy={sending} disabled={!usable} onClick={() => take(keys[0])}>
        Use {keys[0].name}
      </Button>
    );
  else
    buttons = (
      <>
        <Button
          size="sm"
          look="ghost"
          held={sending}
          disabled={!usable || ssh.length === 0}
          onClick={() => setOpen('add')}
        >
          Add mine
        </Button>
        <Button size="sm" busy={sending} disabled={!usable} onClick={() => setOpen('create')}>
          Create key
        </Button>
      </>
    );
  return (
    <>
      {row(buttons, error)}
      {open === 'create' && <CreateKeyDialog names={[]} onSaved={take} onClose={close} />}
      {open === 'add' && <ConnectionDialog providers={ssh} onSaved={take} onClose={close} />}
    </>
  );
}
