import { useState } from 'react';

import { Button } from '@/components/ui/Button';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import ComputeResourcePanel from '../../hosts/ComputeResourcePanel';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { ExtendLease } from './ExtendLease';
import type { LostRequest } from './extension';
import { LeaseFacts } from './LeaseFacts';

export function LeaseTab({
  allocation,
  inventory,
  onOperation,
  onShowOperation,
}: {
  allocation: ComputeAllocation;
  inventory: ServerInventory;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
}) {
  const [extending, setExtending] = useState(false);
  const [lost, setLost] = useState<{ server: string; request: LostRequest | null }>();
  return (
    <>
      <LeaseFacts allocation={allocation} inventory={inventory} onShowOperation={onShowOperation} />
      {allocation.allowed_actions.includes('extend') && (
        <div>
          <Button onClick={() => setExtending(true)}>Extend now</Button>
        </div>
      )}
      <div className="max-w-[46rem]">
        <ComputeResourcePanel
          section="lease"
          allocation={allocation}
          onSaved={inventory.keepAllocation}
          onOperation={onOperation}
        />
      </div>
      {extending && (
        <ExtendLease
          allocation={allocation}
          inventory={inventory}
          lost={lost?.server === allocation.id ? lost.request : null}
          onLost={(request) => setLost({ server: allocation.id, request })}
          onClose={() => setExtending(false)}
        />
      )}
    </>
  );
}
