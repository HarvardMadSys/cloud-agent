'use client';

import { useMemo, useRef, useState } from 'react';

import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { LIST_AREA, PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { PlusIcon } from '@/components/ui/icons';
import { RowMenu } from '@/components/ui/RowMenu';
import type { ComputeConnection } from '@/lib/api/compute';
import { useRefocus } from '@/lib/useRefocus';

import { EMPTY_VALUE } from '../../../console';
import { savedConnections } from '../../../reads/connections';
import { ConnectionDialog, CreateKeyDialog } from '../ConnectionDialog';
import { ConnectionState } from '../ConnectionState';
import { NO_USES, usesLine } from '../connectionUses';
import { NoSecretStore } from '../NoSecretStore';
import { RemoveConnection, UsedBy } from '../RemoveConnection';
import { ServerSettingsPage } from '../ServerSettingsPage';
import { useConnections, type Connections } from '../useConnections';
import { KeyDrawer } from './KeyDrawer';

type Open =
  | 'create'
  | 'add'
  | { show: string }
  | { edit: ComputeConnection }
  | { remove: ComputeConnection };

const ABOUT = (
  <>
    <p>New servers and Server setup use the one that is chosen in Settings › Servers.</p>
    <p>
      A machine accepts a key once its public half is in the SSH user’s ~/.ssh/authorized_keys. A
      new CloudLab or Chameleon server gets it when it is made.
    </p>
    <p>
      Host keys are how a machine is known to be the one you mean. A new cloud server registers its
      own. For a machine you already have, add them with Edit.
    </p>
    <p>Check only makes sure that the private key loads. It signs in nowhere.</p>
  </>
);

function useColumns(
  { data, usable, checking, refusals, check }: Connections,
  setOpen: (open: Open) => void,
) {
  const uses = data?.uses;
  return useMemo<ListColumn<ComputeConnection>[]>(() => {
    const state = (connection: ComputeConnection) => (
      <ConnectionState {...{ connection, checking, refusals }} />
    );
    return [
      {
        key: 'key',
        label: 'Key',
        bones: ['w-24', 'w-56'],
        cell: (key) => (
          <>
            <span className="flex flex-wrap items-center gap-x-2">
              <RowName reach onOpen={() => setOpen({ show: key.id })}>
                {key.name}
              </RowName>
              {uses?.[key.id]?.newServers && <Badge>New servers</Badge>}
            </span>
            <RowLine>
              {key.public_key_fingerprint ? (
                <span className="font-mono">{key.public_key_fingerprint}</span>
              ) : (
                'Check reads its fingerprint'
              )}
            </RowLine>
            <div className={`mt-1 ${PHONE_LINE}`}>{state(key)}</div>
          </>
        ),
      },
      { key: 'state', label: 'State', width: 'w-[22%]', folds: 'phone', cell: state },
      {
        key: 'hosts',
        label: 'Host keys',
        width: 'w-24',
        folds: 'phone',
        end: true,
        cell: ({ host_keys }) => host_keys?.length || <span className={EMPTY_VALUE}>None</span>,
      },
      {
        key: 'uses',
        label: 'Used by',
        width: 'w-[25%]',
        folds: 'phone',
        cell: ({ id }) =>
          usesLine(uses?.[id] ?? NO_USES) || <span className={EMPTY_VALUE}>Nothing</span>,
      },
      {
        key: 'actions',
        label: 'Actions',
        labelHidden: true,
        width: 'w-14',
        end: true,
        cell: (key) => (
          <RowMenu
            label={`Actions for ${key.name}`}
            busy={checking.has(key.id)}
            items={[
              { label: 'Check', disabled: !usable, onSelect: () => check(key) },
              { label: 'Edit', disabled: !usable, onSelect: () => setOpen({ edit: key }) },
              {
                label: 'Remove',
                destructive: true,
                separated: true,
                onSelect: () => setOpen({ remove: key }),
              },
            ]}
          />
        ),
      },
    ];
  }, [uses, checking, refusals, usable, check, setOpen]);
}

export default function SshKeysPage() {
  const connections = useConnections(savedConnections);
  const { data, usable } = connections;
  const [open, setOpen] = useState<Open | null>(null);
  const columns = useColumns(connections, setOpen);
  const close = () => setOpen(null);
  const title = useRef<HTMLHeadingElement>(null);
  const refocus = useRefocus(title, title);

  const ssh = data?.catalog.providers.filter(({ id }) => id === 'existing_ssh') ?? [];
  const keys = data?.connections.filter(({ provider_id }) => provider_id === 'existing_ssh');
  const uses = data?.uses;
  const saved = (connection: ComputeConnection) => {
    close();
    connections.saved(connection);
  };
  const wants = <T extends object>(name: string): T | null =>
    open && typeof open === 'object' && name in open ? (open as T) : null;
  const shown = wants<{ show: string }>('show')?.show ?? null;
  const edited = wants<{ edit: ComputeConnection }>('edit')?.edit;
  const leaving = wants<{ remove: ComputeConnection }>('remove')?.remove;
  const sshKey = keys?.find(({ id }) => id === shown);
  return (
    <ServerSettingsPage
      title="SSH keys"
      titleRef={title}
      about={ABOUT}
      denied={connections.denied}
      read={connections}
      actions={
        <>
          <Button disabled={!usable || ssh.length === 0} onClick={() => setOpen('add')}>
            Add mine
          </Button>
          <Button
            look="primary"
            disabled={!usable || ssh.length === 0}
            onClick={() => setOpen('create')}
          >
            <PlusIcon size={16} />
            Create key
          </Button>
        </>
      }
    >
      {data && !usable && <NoSecretStore />}
      <div className={LIST_AREA}>
        <ListTable
          name="admin:ssh-keys"
          what="SSH keys"
          label="SSH keys"
          columns={columns}
          rowKey={({ id }) => id}
          rows={keys ?? null}
          open={shown}
          onWalk={(id) => setOpen({ show: id })}
          loading={connections.loading}
          error={connections.error}
          onRetry={connections.retry}
          empty={<p>No SSH keys yet.</p>}
        />
      </div>
      {sshKey && (
        <KeyDrawer sshKey={sshKey} usedBy={<UsedBy uses={uses?.[sshKey.id]} />} onClose={close} />
      )}
      {open === 'create' && (
        <CreateKeyDialog
          names={keys?.map(({ name }) => name) ?? []}
          onSaved={saved}
          onClose={close}
        />
      )}
      {(open === 'add' || edited) && ssh.length > 0 && (
        <ConnectionDialog providers={ssh} connection={edited} onSaved={saved} onClose={close} />
      )}
      {leaving && (
        <RemoveConnection
          connection={leaving}
          uses={uses?.[leaving.id]}
          onRemoved={() => {
            close();
            connections.removed(leaving);
            refocus([]);
          }}
          onClose={close}
        />
      )}
    </ServerSettingsPage>
  );
}
