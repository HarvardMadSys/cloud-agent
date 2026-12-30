'use client';

import Link from 'next/link';
import { useMemo, useRef, useState, type ReactNode } from 'react';

import type { AgentRunnerHostPool } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { useDrawn } from '@/components/ui/BelowRead';
import { Button } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';

import { LINK_REACH, Notice, PAGE_STACK } from '../console';
import { ADD_SERVER_HREF } from '../serverName';
import type { PartRead } from '../useAdminRead';
import { TEXT_LINK } from './compute-ui';
import ComputeServerList, { type ComputeServerGroup } from './ComputeServerList';
import { withPool, type KnownHost } from './hostState';
import InventoryUnread from './InventoryUnread';
import { OperationsDrawer } from './OperationsDrawer';
import { removedServers } from './removedServers';
import { RemovedServersDrawer } from './RemovedServersDrawer';
import ServersHead from './ServersHead';
import type { ServerLoad } from './serverLoad';
import { currentServers, type ServerSummary } from './serverStatus';
import { isActive, useServerInventory, type ServerInventory } from './useServerInventory';

const NO_HOSTS: KnownHost[] = [];

/** What can be done to the servers of the list, from the inventory that it is drawn from. */
export interface ServerMenus {
  menu: (id: string, inventory: ServerInventory) => ReactNode;
  /** What the entries of the menus open. */
  dialogs: (inventory: ServerInventory) => ReactNode;
}

/** The servers of the list, once it has them. */
function listedServers(
  inventory: ComputeServerSnapshot | null,
  serversFailed: boolean,
  hostsPending: boolean,
  serverGroups: ComputeServerGroup[] | undefined,
): PartRead<ServerSummary[]> {
  return {
    data: inventory && !hostsPending ? currentServers(inventory, serverGroups) : null,
    error: serversFailed ? 'The servers were not read' : null,
  };
}

/** The list of servers, with the operations and those removed. Each server has its own page. */
export default function ComputeResources({
  onHostsChanged,
  onInventory,
  placementControl,
  activeHost,
  serverGroups,
  header,
  banners,
  figures,
  hosts = NO_HOSTS,
  onPool,
  hostsPending = false,
  loadOf,
  showOperations = false,
  onOperationsClosed,
  menus,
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
  /** The figures over the list, from the servers it shows. */
  figures?: (servers: PartRead<ServerSummary[]>) => ReactNode;
  /** The pool's hosts, whose states the list shows. The removed ones are listed apart. */
  hosts?: KnownHost[];
  /** The pool that forgetting a host answered with. */
  onPool?: (pool: AgentRunnerHostPool) => void;
  /** The page has yet to read the hosts that `serverGroups` and `loadOf` tell of. */
  hostsPending?: boolean;
  loadOf?: (hosts: string[]) => ServerLoad | null;
  /** Opens with the operations over the list, as after a server was added. */
  showOperations?: boolean;
  onOperationsClosed?: () => void;
  menus?: ServerMenus;
}) {
  const inventory = useServerInventory({ onHostsChanged, onInventory });
  const { catalog, providersFailed, serversFailed } = inventory;
  const [open, setOpen] = useState<'operations' | 'removed' | null>(
    showOperations ? 'operations' : null,
  );
  const close = () => setOpen(null);
  const operationsButton = useRef<HTMLButtonElement>(null);
  const servers = useMemo(
    () => inventory.inventory && withPool(inventory.inventory, hosts),
    [inventory.inventory, hosts],
  );
  const removed = removedServers(inventory.allocations, hosts, catalog);

  const { visibleOperations } = inventory;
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
        active={visibleOperations.filter((item) => isActive(item, visibleOperations)).length}
        operationsButton={operationsButton}
        onActivity={() => setOpen('operations')}
      />
      {banners}
      {catalog?.secret_store_configured === false && (
        <Notice warning>
          No server can be added before the server credential key is set.{' '}
          <Link href={ADD_SERVER_HREF} className={`${TEXT_LINK} ${LINK_REACH}`}>
            Create the server credential key
          </Link>
        </Notice>
      )}
      <InventoryUnread inventory={inventory} />
      {figures?.(listedServers(servers, serversFailed, hostsPending, serverGroups))}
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
        inventory={servers}
        catalog={catalog}
        activeHost={
          activeHost === undefined ? (inventory.inventory?.active_host ?? null) : activeHost
        }
        placement={placementControl}
        loadOf={loadOf}
        menuOf={menus && ((id) => menus.menu(id, inventory))}
      />
      {menus?.dialogs(inventory)}
      {open === 'operations' && (
        <OperationsDrawer
          inventory={inventory}
          returnFocus={operationsButton}
          onClose={() => {
            close();
            onOperationsClosed?.();
          }}
        />
      )}
      {open === 'removed' && (
        <RemovedServersDrawer
          servers={removed}
          onPool={(pool) => onPool?.(pool)}
          onForgotten={() => void inventory.refresh()}
          onClose={close}
        />
      )}
    </section>
  );
}
