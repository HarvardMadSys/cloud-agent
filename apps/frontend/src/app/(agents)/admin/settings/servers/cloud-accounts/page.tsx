'use client';

import { useSearchParams } from 'next/navigation';
import { useEffect, useMemo, useRef, useState, type ComponentProps } from 'react';

import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { LIST_AREA, PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { Button } from '@/components/ui/Button';
import { PlusIcon } from '@/components/ui/icons';
import { RowMenu } from '@/components/ui/RowMenu';
import type { ComputeConnection, ComputeProvider } from '@/lib/api/compute';
import { useRefocus } from '@/lib/useRefocus';

import { EMPTY_VALUE } from '../../../console';
import { savedConnections } from '../../../reads/connections';
import { ConnectionDialog } from '../ConnectionDialog';
import { ConnectionState } from '../ConnectionState';
import { NO_USES, usesLine } from '../connectionUses';
import { NoSecretStore } from '../NoSecretStore';
import { RemoveConnection } from '../RemoveConnection';
import { ServerSettingsPage } from '../ServerSettingsPage';
import { useConnections, type Connections } from '../useConnections';
import { AccountDrawer } from './AccountDrawer';

type Form = { add: string | null } | { edit: ComputeConnection };
type Open = Form | { show: string } | { remove: ComputeConnection };

const cloudProviders = (data: Connections['data']) =>
  data?.catalog.providers.filter(({ id }) => id !== 'existing_ssh') ?? [];

const providerName = (providers: ComputeProvider[] | undefined, id: string) =>
  providers?.find((item) => item.id === id)?.label ?? id;

function useColumns(
  { data, usable, checking, refusals, check }: Connections,
  setOpen: (open: Open) => void,
) {
  const providers = data?.catalog.providers;
  const uses = data?.uses;
  return useMemo<ListColumn<ComputeConnection>[]>(() => {
    const provider = (id: string) => providerName(providers, id);
    const state = (connection: ComputeConnection) => (
      <ConnectionState {...{ connection, checking, refusals }} />
    );
    return [
      {
        key: 'account',
        label: 'Account',
        cell: (account) => (
          <>
            <RowName reach onOpen={() => setOpen({ show: account.id })}>
              {account.name}
            </RowName>
            <RowLine className={PHONE_LINE}>{provider(account.provider_id)}</RowLine>
            <div className={`mt-1 ${PHONE_LINE}`}>{state(account)}</div>
          </>
        ),
      },
      {
        key: 'provider',
        label: 'Provider',
        width: 'w-[18%]',
        folds: 'phone',
        cell: ({ provider_id }) => provider(provider_id),
      },
      { key: 'state', label: 'State', width: 'w-[25%]', folds: 'phone', cell: state },
      {
        key: 'uses',
        label: 'Used by',
        width: 'w-[28%] list-phone:w-[34%]',
        cell: ({ id }) =>
          usesLine(uses?.[id] ?? NO_USES) || <span className={EMPTY_VALUE}>Nothing</span>,
      },
      {
        key: 'actions',
        label: 'Actions',
        labelHidden: true,
        width: 'w-14',
        end: true,
        cell: (account) => (
          <RowMenu
            label={`Actions for ${account.name}`}
            busy={checking.has(account.id)}
            items={[
              { label: 'Check', disabled: !usable, onSelect: () => check(account) },
              { label: 'Edit', disabled: !usable, onSelect: () => setOpen({ edit: account }) },
              {
                label: 'Remove',
                destructive: true,
                separated: true,
                onSelect: () => setOpen({ remove: account }),
              },
            ]}
          />
        ),
      },
    ];
  }, [providers, uses, checking, refusals, usable, check, setOpen]);
}

/** The form for a new account, or for the one that is edited. */
function AccountDialog({
  clouds,
  open,
  ...dialog
}: {
  clouds: ComputeProvider[];
  open: Form;
} & Pick<ComponentProps<typeof ConnectionDialog>, 'onSaved' | 'onClose'>) {
  if ('add' in open)
    return (
      <ConnectionDialog
        providers={clouds}
        adding={clouds.some(({ id }) => id === open.add) ? open.add : null}
        {...dialog}
      />
    );
  const providers = clouds.filter(({ id }) => id === open.edit.provider_id);
  if (providers.length === 0) return null;
  return <ConnectionDialog providers={providers} connection={open.edit} {...dialog} />;
}

/** What is open: at first the form that the address asks for with `?add=` or `?edit=`. */
function useOpen(accounts: ComputeConnection[] | undefined) {
  const search = useSearchParams();
  const [adding, editing] = [search.get('add'), search.get('edit')];
  const [open, setOpen] = useState<Open | null>(adding === null ? null : { add: adding });
  /** The account whose form the address asks for, until the accounts are read. */
  const [wanted, setWanted] = useState(editing);
  useEffect(() => {
    if (adding === null && editing === null) return;
    // It has opened the form. A reload or Back would open it again.
    const url = new URL(window.location.href);
    url.searchParams.delete('add');
    url.searchParams.delete('edit');
    window.history.replaceState(null, '', `${url.pathname}${url.search}`);
  }, [adding, editing]);
  if (wanted !== null && accounts) {
    const account = accounts.find(({ id }) => id === wanted);
    setWanted(null);
    if (account) setOpen({ edit: account });
  }
  return [open, setOpen] as const;
}

export default function CloudAccountsPage() {
  const connections = useConnections(savedConnections);
  const { data, usable } = connections;
  const accounts = data?.connections.filter(({ provider_id }) => provider_id !== 'existing_ssh');
  const [open, setOpen] = useOpen(accounts);
  const columns = useColumns(connections, setOpen);
  const close = () => setOpen(null);
  const title = useRef<HTMLHeadingElement>(null);
  const refocus = useRefocus(title, title);

  const clouds = cloudProviders(data);
  const uses = data?.uses;
  const shownId = open && 'show' in open ? open.show : null;
  const shown = accounts?.find(({ id }) => id === shownId);
  const saved = (connection: ComputeConnection) => {
    close();
    connections.saved(connection);
  };
  return (
    <ServerSettingsPage
      title="Cloud accounts"
      titleRef={title}
      about="Add server and auto-scaling choose from these accounts."
      denied={connections.denied}
      read={connections}
      actions={
        <Button
          look="primary"
          disabled={!usable || clouds.length === 0}
          onClick={() => setOpen({ add: null })}
        >
          <PlusIcon size={16} />
          Add account
        </Button>
      }
    >
      {data && !usable && <NoSecretStore />}
      <div className={LIST_AREA}>
        <ListTable
          name="admin:cloud-accounts"
          what="cloud accounts"
          label="Cloud accounts"
          columns={columns}
          rowKey={({ id }) => id}
          rows={accounts ?? null}
          open={shownId}
          onWalk={(id) => setOpen({ show: id })}
          loading={connections.loading}
          error={connections.error}
          onRetry={connections.retry}
          empty={<p>No cloud accounts yet.</p>}
        />
      </div>
      {shown && (
        <AccountDrawer
          account={shown}
          provider={providerName(clouds, shown.provider_id)}
          uses={uses?.[shown.id]}
          onClose={close}
        />
      )}
      {open && 'remove' in open ? (
        <RemoveConnection
          connection={open.remove}
          uses={uses?.[open.remove.id]}
          onRemoved={() => {
            close();
            connections.removed(open.remove);
            refocus([]);
          }}
          onClose={close}
        />
      ) : open && !('show' in open) && usable && clouds.length > 0 ? (
        <AccountDialog clouds={clouds} open={open} onSaved={saved} onClose={close} />
      ) : null}
    </ServerSettingsPage>
  );
}
