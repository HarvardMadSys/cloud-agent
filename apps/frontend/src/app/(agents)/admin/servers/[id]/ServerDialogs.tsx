import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import ComputeResourcePanel from '../../hosts/ComputeResourcePanel';
import { Panel } from '../../hosts/compute-ui';
import OperationPanels from '../../hosts/OperationPanels';
import RemoveComputeServer from '../../hosts/RemoveComputeServer';
import type { ServerInventory } from '../../hosts/useServerInventory';
import type { OneServer } from './oneServer';
import { moveHoldsRelease } from './ServerHead';

export type ServerDialog = 'release' | 'remove' | { operation: string } | null;

export function ServerDialogs({
  open,
  onOpen,
  server: { id, name, allocation, hosts },
  inventory,
  onOperation,
  onHistory,
  onChanged,
  onRemoved,
}: {
  open: ServerDialog;
  onOpen: (dialog: ServerDialog) => void;
  server: OneServer;
  inventory: ServerInventory;
  onOperation: (operation: ComputeOperation) => void;
  onHistory: () => void;
  /** Some of the server's records are gone, and it is not. */
  onChanged: () => void;
  onRemoved: () => void;
}) {
  const close = () => onOpen(null);
  if (open === 'release' && allocation)
    return (
      <Panel title={`Release ${name}`} onClose={close}>
        <Release allocation={allocation} onOperation={onOperation} />
      </Panel>
    );
  if (open === 'remove')
    return (
      <Panel title={`Remove ${name} from the list`} onClose={close}>
        <RemoveComputeServer
          name={name}
          allocation={allocation ?? undefined}
          hosts={hosts}
          onRemoved={onRemoved}
          onPartialRemoval={onChanged}
          onCancel={close}
          onShowActivity={allocation ? onHistory : undefined}
          release={
            allocation?.allowed_actions.includes('retire')
              ? { label: 'Release server', onSelect: () => onOpen('release') }
              : undefined
          }
        />
      </Panel>
    );
  if (open === null || typeof open === 'string') return null;
  return (
    <OperationPanels
      inventory={inventory}
      open={{ id: open.operation }}
      onOpen={close}
      serverId={id}
    />
  );
}

function Release({
  allocation,
  onOperation,
}: {
  allocation: ComputeAllocation;
  onOperation: (operation: ComputeOperation) => void;
}) {
  if (!allocation.allowed_actions.includes('retire') && moveHoldsRelease(allocation))
    return (
      <p className="text-sm leading-6 text-secondary">
        This server cannot be released while its move to a replacement is blocked. Retry or cancel
        the move in History first. If the replacement’s creation is not confirmed, resolve that
        before you cancel.
      </p>
    );
  return (
    <ComputeResourcePanel
      section="retire"
      allocation={allocation}
      onSaved={() => undefined}
      onOperation={onOperation}
    />
  );
}
