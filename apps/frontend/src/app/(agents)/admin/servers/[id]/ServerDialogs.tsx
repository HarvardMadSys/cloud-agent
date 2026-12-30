import type { ComputeOperation } from '@/lib/api/compute';

import { OperationDrawer } from '../../hosts/OperationsDrawer';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import type { OneServer, ServerNode } from './oneServer';
import { ReleaseServer } from './ReleaseServer';
import { RemoveServer } from './RemoveServer';

/** What is asked about the server, one of its nodes to remove, or an operation to show. */
export type ServerDialog = 'release' | 'remove' | { node: string } | { operation: string } | null;

export function ServerDialogs({
  open,
  onOpen,
  server,
  nodes,
  pool,
  inventory,
  onOperation,
  onHistory,
  onRemoved,
  onGone,
  onLeaving,
}: {
  open: ServerDialog;
  onOpen: (dialog: ServerDialog) => void;
  server: OneServer;
  nodes: ServerNode[];
  pool: RunnerPool;
  inventory: ServerInventory;
  onOperation: (operation: ComputeOperation) => void;
  onHistory: () => void;
  /** `name` is out of use. */
  onRemoved: (name: string) => void;
  /** The list no longer has the server. */
  onGone: () => void;
  /** Its release or its removal is under way, or done: the list will not have it for long. */
  onLeaving?: () => void;
}) {
  const { allocation } = server;
  const close = () => onOpen(null);
  const source =
    inventory.catalog?.providers.find(({ id }) => id === allocation?.provider_id)?.label ??
    allocation?.provider_id ??
    '';
  /** How many sandboxes these hosts hold; null while no inventory was read. */
  const sandboxesOn = (hosts: string[]) =>
    inventory.inventory &&
    inventory.inventory.hosts
      .filter(({ host }) => hosts.includes(host))
      .reduce((total, host) => total + host.retained_groups, 0);
  const own = pool.hosts.filter(({ host }) => server.hosts.includes(host));

  if (open === 'release' && allocation)
    return (
      <ReleaseServer
        allocation={allocation}
        source={source}
        sandboxes={sandboxesOn(server.hosts)}
        turns={own.reduce((total, host) => total + host.slots_used, 0)}
        onOperation={(operation) => {
          onLeaving?.();
          onOperation(operation);
        }}
        onHistory={onHistory}
        onDenied={pool.deny}
        onClose={close}
      />
    );
  const removal = {
    source,
    pool,
    onHistory,
    onClose: close,
    operations: inventory.operations,
    onRead: () => Promise.all([pool.load(true), inventory.refresh()]),
  };
  if (open === 'remove')
    return (
      <RemoveServer
        {...removal}
        name={server.name}
        hosts={own}
        records={{ hosts: server.hosts, allocation }}
        sandboxes={sandboxesOn(server.hosts)}
        onRelease={
          allocation?.allowed_actions.includes('retire') ? () => onOpen('release') : undefined
        }
        onStopped={(pending) => {
          onLeaving?.();
          // What a removal waits for is in the page's own status.
          if (pending) return close();
          onRemoved(server.name);
          if (!allocation) onGone();
        }}
        onForgotten={() => {
          onLeaving?.();
          onRemoved(server.name);
          onGone();
        }}
      />
    );
  if (open === null || open === 'release') return null;
  if ('node' in open) {
    const node = nodes.find(({ name }) => name === open.node);
    if (!node) return null;
    return (
      <RemoveServer
        {...removal}
        node
        name={node.name}
        hosts={node.members}
        records={null}
        sandboxes={sandboxesOn(node.members.map(({ host }) => host))}
        onStopped={(pending) => (pending ? close() : onRemoved(node.name))}
        onForgotten={close}
      />
    );
  }
  return <OperationDrawer id={open.operation} inventory={inventory} onClose={close} />;
}
