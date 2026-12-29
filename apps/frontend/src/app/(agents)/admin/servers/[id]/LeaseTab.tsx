import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import ComputeResourcePanel from '../../hosts/ComputeResourcePanel';
import type { ServerInventory } from '../../hosts/useServerInventory';

export function LeaseTab({
  allocation,
  inventory,
  onOperation,
}: {
  allocation: ComputeAllocation;
  inventory: ServerInventory;
  onOperation: (operation: ComputeOperation) => void;
}) {
  return (
    <div className="max-w-[46rem]">
      <ComputeResourcePanel
        section="lease"
        allocation={allocation}
        onSaved={inventory.keepAllocation}
        onOperation={onOperation}
      />
    </div>
  );
}
