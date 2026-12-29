'use client';

import { useState, type ReactNode } from 'react';

import type { ComputeCatalog, ComputeServerSnapshot } from '@/lib/api/compute';
import { useDrawn } from '@/components/ui/BelowRead';
import { ErrorText } from '@/components/ui/ErrorText';

import { PAGE_STACK } from '../console';
import AddComputeServer from './AddComputeServer';
import { Panel } from './compute-ui';
import ComputeServerList, { type ComputeServerGroup } from './ComputeServerList';
import { addServerBlocked, NO_SECRET_STORE } from './InventoryActions';
import InventoryUnread from './InventoryUnread';
import OperationPanels, { type OpenOperations } from './OperationPanels';
import ServersHead from './ServersHead';
import type { ServerLoad } from './serverLoad';
import { isActive, useServerInventory } from './useServerInventory';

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
  footer,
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
  /** What the page adds under the inventory. */
  footer?: ReactNode;
  /** The page has yet to read the hosts that `serverGroups` and `loadOf` tell of. */
  hostsPending?: boolean;
  loadOf?: (hosts: string[]) => ServerLoad | null;
}) {
  const inventory = useServerInventory({ onHostsChanged, onInventory });
  const { catalog, providersFailed, serversFailed } = inventory;
  const [adding, setAdding] = useState(false);
  const [operations, setOperations] = useState<OpenOperations>(null);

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
        onActivity={() => setOperations('list')}
        onAdd={() => setAdding(true)}
      />
      {banners}
      <SecretStoreNotice catalog={catalog} drawn={drawn} />
      <InventoryUnread inventory={inventory} />
      <ComputeServerList
        loading={!drawn}
        footer={footer}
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
      <OperationPanels inventory={inventory} open={operations} onOpen={setOperations} />
      {adding && catalog && (
        <Panel title="Add server" onClose={() => setAdding(false)}>
          <AddComputeServer
            catalog={catalog}
            connections={inventory.connections}
            onOperation={(operation, submitted) => {
              inventory.keepOperation(operation);
              if (!submitted) return;
              setAdding(false);
              setOperations({ id: operation.id });
            }}
          />
        </Panel>
      )}
    </section>
  );
}
