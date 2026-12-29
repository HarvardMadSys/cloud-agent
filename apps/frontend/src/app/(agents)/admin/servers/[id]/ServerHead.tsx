import type { ReactNode } from 'react';

import { PageHeader } from '@/components/ui/PageHeader';
import { RowMenu, type RowMenuItem } from '@/components/ui/RowMenu';
import type { ComputeAllocation } from '@/lib/api/compute';

import { DetailLines } from '../../console';
import { LiveState } from '../../hosts/ComputeServerList';
import { placementHosts } from '../../hosts/format';
import { isTerminalAllocation } from '../../hosts/serverStatus';
import type { HostActions } from '../../hosts/useHostActions';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { heldBeside, NodeReason, PauseButton } from './nodeState';
import type { OneServer, ServerNode } from './oneServer';

/** Whether a blocked move that can be cancelled is why the release is not offered. */
export function moveHoldsRelease(allocation: ComputeAllocation): boolean {
  return (
    allocation.rotation?.last?.state === 'blocked' &&
    allocation.desired_state !== 'absent' &&
    !isTerminalAllocation(allocation)
  );
}

function offersRelease(allocation: ComputeAllocation | null): boolean {
  return (
    allocation !== null &&
    (allocation.allowed_actions.includes('retire') || moveHoldsRelease(allocation))
  );
}

export function ServerHead({
  back,
  server,
  nodes,
  pool,
  inventory,
  actions,
  onRelease,
  onRemove,
}: {
  back: ReactNode;
  server: OneServer;
  nodes: ServerNode[];
  pool: RunnerPool;
  inventory: ServerInventory;
  actions: HostActions;
  onRelease: () => void;
  onRemove: () => void;
}) {
  // Where there are several, each has its own state and controls under the tabs.
  const node = nodes.length === 1 ? nodes[0] : undefined;
  const own = pool.hosts.filter((host) => server.hosts.includes(host.host));
  const startsHere = own.some((host) => host.host === pool.pool?.activeHost);
  const ready = startsHere
    ? []
    : placementHosts(own, inventory.inventory, pool.executionProfile).map((host) => host.host);
  const busy = pool.busy !== false;

  const items: RowMenuItem[] = ready.map((host) => ({
    label: `Start new sandboxes here${ready.length > 1 ? ` · ${host}` : ''}`,
    onSelect: () => actions.startHere(host, server.name),
  }));
  for (const held of nodes.flatMap(heldBeside))
    items.push({ label: held.label, onSelect: () => actions.resume([held.host]) });
  const leaving: RowMenuItem[] = [];
  // Nothing that ends a server is offered before it is known what its hosts do.
  if (pool.pool !== null) {
    if (offersRelease(server.allocation))
      leaving.push({ label: 'Release server', onSelect: onRelease });
    leaving.push({ label: 'Remove server', onSelect: onRemove });
  }
  leaving.forEach((item, index) =>
    items.push({ ...item, destructive: true, separated: index === 0 && items.length > 0 }),
  );

  return (
    <PageHeader
      back={back}
      title={server.name}
      actions={
        <>
          {node && <PauseButton node={node} busy={busy} actions={actions} />}
          <RowMenu label="Server actions" items={items} width={224} busy={busy} />
        </>
      }
    >
      <DetailLines
        states={
          <>
            <LiveState read={server.status} />
            {node && <NodeReason host={node.host} readAtMs={pool.readAtMs} />}
            {startsHere && <span className="text-secondary">New sandboxes start here</span>}
          </>
        }
      />
    </PageHeader>
  );
}
