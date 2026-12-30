import type { ReactNode } from 'react';

import { PageHeader } from '@/components/ui/PageHeader';
import { RowMenu } from '@/components/ui/RowMenu';

import { DetailLines } from '../../console';
import { LiveState } from '../../hosts/serverCells';
import type { HostActions } from '../../hosts/useHostActions';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { NodeReason, PauseButton } from './nodeState';
import { isGroup, type OneServer, type ServerNode } from './oneServer';
import { serverMenu, startsHere } from './serverMenu';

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
  // The machines of a group have their own state and controls under the tabs.
  const node = isGroup(server, nodes) ? undefined : nodes[0];
  const busy = pool.busy !== false;
  const items = serverMenu({ server, nodes, pool, inventory, actions, onRelease, onRemove });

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
            {startsHere(server, pool) && (
              <span className="text-secondary">New sandboxes start here</span>
            )}
          </>
        }
      />
    </PageHeader>
  );
}
