'use client';

import { useState, type ReactNode } from 'react';

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';
import type { ComputeCatalog, ComputeServerSnapshot } from '@/lib/api/compute';
import { useDrawn } from '@/components/ui/BelowRead';
import { Button } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';

import { PAGE_STACK } from '../console';
import AddComputeServer from './AddComputeServer';
import { Panel } from './compute-ui';
import ComputeServerList, { type ComputeServerGroup } from './ComputeServerList';
import { addServerBlocked, NO_SECRET_STORE } from './InventoryActions';
import InventoryUnread from './InventoryUnread';
import { OperationsDrawer } from './OperationsDrawer';
import { removedServers } from './removedServers';
import { RemovedServersDrawer } from './RemovedServersDrawer';
import ServersHead from './ServersHead';
import type { ServerLoad } from './serverLoad';
import { isActive, useServerInventory } from './useServerInventory';

const NO_HOSTS: AgentRunnerHost[] = [];

function SecretStoreNotice({ catalog, drawn }: { catalog: ComputeCatalog | null; drawn: boolean }) {
  if (!drawn || !catalog || catalog.secret_store_configured) return null;
  return <p className="text-sm text-status-warning">{NO_SECRET_STORE}</p>;
}

/** The list of servers, with Add server and the operations. Each server has a page of its own. */
export default function ComputeResources({
  onHostsChanged,
  onInventory,
  placementControl,
  activeHost,
  serverGroups,
  header,
  banners,
  hosts = NO_HOSTS,
  onPool,
  hostsPending = false,
  loadOf,
}: {
  onHostsChanged: () => void;
  onInventory?: (inventory: ComputeServerSnapshot) => void;
  placementControl?: ReactNode;
  activeHost?: string | null;
  serverGroups?: ComputeServerGroup[];
  /** The page's heading, with the inventory's actions. */
  header?: (actions: ReactNode) => ReactNode;
  /** The page's own notices, shown under the heading row. */
  banners?: ReactNode;
  /** The pool's hosts, of which the removed ones are listed apart. */
  hosts?: AgentRunnerHost[];
  /** The pool that forgetting a host answered with. */
  onPool?: (pool: AgentRunnerHostPool) => void;
  /** The page has yet to read the hosts that `serverGroups` and `loadOf` tell of. */
  hostsPending?: boolean;
  loadOf?: (hosts: string[]) => ServerLoad | null;
}) {
  const inventory = useServerInventory({ onHostsChanged, onInventory });
  const { catalog, providersFailed, serversFailed } = inventory;
  const [open, setOpen] = useState<'add' | 'operations' | 'removed' | null>(null);
  const close = () => setOpen(null);
  const removed = removedServers(inventory.allocations, hosts, catalog);

  // The list is drawn once, when its rows, their figures and the controls over it are all known.
  const drawn = useDrawn(
    !hostsPending &&
      (catalog !== null || providersFailed) &&
      (inventory.inventory !== null || serversFailed),
  );

  if (inventory.denied)
    return (
      <ErrorText className="mt-6 text-sm" role="alert">
        Resource management access was revoked.
      </ErrorText>
    );

  return (
    <section className={PAGE_STACK} aria-label="Servers">
      <ServersHead
        header={header}
        active={inventory.visibleOperations.filter(isActive).length}
        blocked={addServerBlocked(catalog, providersFailed)}
        onActivity={() => setOpen('operations')}
        onAdd={() => setOpen('add')}
      />
      {banners}
      <SecretStoreNotice catalog={catalog} drawn={drawn} />
      <InventoryUnread inventory={inventory} />
      <ComputeServerList
        loading={!drawn}
        removed={
          removed.length > 0 && (
            <Button look="ghost" onClick={() => setOpen('removed')}>
              Removed <span className="text-xs text-muted">{removed.length}</span>
            </Button>
          )
        }
        allocations={inventory.allocations}
        serverGroups={serverGroups}
        inventory={inventory.inventory}
        catalog={catalog}
        activeHost={
          activeHost === undefined ? (inventory.inventory?.active_host ?? null) : activeHost
        }
        placement={placementControl}
        loadOf={loadOf}
      />
      {open === 'operations' && <OperationsDrawer inventory={inventory} onClose={close} />}
      {open === 'removed' && (
        <RemovedServersDrawer
          servers={removed}
          onPool={(pool) => onPool?.(pool)}
          onForgotten={() => void inventory.refresh()}
          onClose={close}
        />
      )}
      {open === 'add' && catalog && (
        <Panel title="Add server" onClose={close}>
          <AddComputeServer
            catalog={catalog}
            connections={inventory.connections}
            onOperation={(operation, submitted) => {
              inventory.keepOperation(operation);
              // The new server is the first entry.
              if (submitted) setOpen('operations');
            }}
          />
        </Panel>
      )}
    </section>
  );
}
