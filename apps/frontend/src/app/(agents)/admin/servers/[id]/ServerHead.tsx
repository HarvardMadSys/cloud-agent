import type { ReactNode } from 'react';

import { PageHeader } from '@/components/ui/PageHeader';
import { RowMenu, type RowMenuItem } from '@/components/ui/RowMenu';
import type { ComputeAllocation } from '@/lib/api/compute';

import { DetailLines } from '../../console';
import { LiveState } from '../../hosts/ComputeServerList';
import { placementHosts } from '../../hosts/format';
import { isTerminalAllocation } from '../../hosts/serverStatus';
import { removalWaits, type HostActions } from '../../hosts/useHostActions';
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

/** The statuses of a host that Remove server stops, before its records can go. */
const AT_WORK = new Set(['online', 'draining']);

export function ServerHead({
  back,
  server,
  nodes,
  pool,
  inventory,
  actions,
  onRelease,
  onForget,
}: {
  back: ReactNode;
  server: OneServer;
  nodes: ServerNode[];
  pool: RunnerPool;
  inventory: ServerInventory;
  actions: HostActions;
  onRelease: () => void;
  onForget: () => void;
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
  if (pool.pool !== null && offersRelease(server.allocation))
    leaving.push({ label: 'Release server', onSelect: onRelease });
  if (node)
    leaving.push({
      label: removalWaits(node.host) ? 'Remove now' : 'Remove server',
      onSelect: () => actions.remove(node.host),
    });
  // Also where no agent of the server can be stopped here, such as one that never came up.
  if (pool.pool !== null && !nodes.some(({ host }) => AT_WORK.has(host.status)))
    leaving.push({ label: 'Forget server', onSelect: onForget });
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
