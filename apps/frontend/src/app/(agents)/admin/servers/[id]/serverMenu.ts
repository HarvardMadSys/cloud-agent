import type { RowMenuItem } from '@/components/ui/RowMenu';
import type { ComputeAllocation } from '@/lib/api/compute';

import { placementHosts } from '../../hosts/format';
import { isTerminalAllocation } from '../../hosts/serverStatus';
import type { HostActions } from '../../hosts/useHostActions';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { heldBeside, pauseAction } from './nodeState';
import { isGroup, type OneServer, type ServerNode } from './oneServer';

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

const ownHosts = (server: OneServer, pool: RunnerPool) =>
  pool.hosts.filter((host) => server.hosts.includes(host.host));

/** Whether new sandboxes are sent to the server. */
export const startsHere = (server: OneServer, pool: RunnerPool) =>
  ownHosts(server, pool).some((host) => host.host === pool.pool?.activeHost);

/** What the menu of a server has, on its page and in the list: only what can be done to it now. */
export function serverMenu({
  server,
  nodes,
  pool,
  inventory,
  actions,
  withPause = false,
  onRelease,
  onRemove,
}: {
  server: OneServer;
  nodes: ServerNode[];
  pool: RunnerPool;
  inventory: ServerInventory;
  actions: HostActions;
  /** For the list. The page has a button for it beside its menu. */
  withPause?: boolean;
  onRelease: RowMenuItem['onSelect'];
  onRemove: RowMenuItem['onSelect'];
}): RowMenuItem[] {
  const ready = startsHere(server, pool)
    ? []
    : placementHosts(ownHosts(server, pool), inventory.inventory, pool.executionProfile);
  const items: RowMenuItem[] = [];
  // The machines of a group are paused one by one, on the server's page.
  const machine = isGroup(server, nodes) ? undefined : nodes[0];
  const pause = withPause && machine ? pauseAction(machine, actions) : null;
  if (pause) items.push({ label: pause.label, onSelect: pause.act });
  for (const { host } of ready)
    items.push({
      label: `Start new sandboxes here${ready.length > 1 ? ` · ${host}` : ''}`,
      onSelect: () => actions.startHere(host, server.name),
    });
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
  return items;
}
