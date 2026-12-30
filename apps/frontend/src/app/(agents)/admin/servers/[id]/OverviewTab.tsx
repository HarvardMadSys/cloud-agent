import { ErrorText } from '@/components/ui/ErrorText';
import { Fact, Facts } from '@/components/ui/Facts';
import type { ComputeOperation } from '@/lib/api/compute';

import { DETAIL_COLUMN } from '../../console';
import CapacityPanel from '../../hosts/CapacityPanel';
import ComputeResourcePanel from '../../hosts/ComputeResourcePanel';
import { CapabilityCell } from '../../hosts/hostCells';
import {
  concurrencyFacts,
  cpuCell,
  executionSlotsCell,
  groupCapacityFacts,
  memoryCell,
  storageCell,
  type HostGroupCapacity,
} from '../../hosts/capacity';
import { reasonLabel } from '../../hosts/sandboxCapacity';
import { Sandboxes } from '../../hosts/serverCells';
import { SetupNeedsAttention } from '../../hosts/ServerOperations';
import { allocationHosts, sandboxesOn, type InventoryHost } from '../../hosts/serverStatus';
import { useCapacityHistory } from '../../hosts/useCapacityHistory';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { NoNode } from './nodeState';
import type { OneServer, ServerNode } from './oneServer';

export function OverviewTab({
  shown,
  server,
  node,
  pool,
  inventory,
  onOperation,
  onShowOperation,
}: {
  shown: boolean;
  server: OneServer;
  node: ServerNode | undefined;
  pool: RunnerPool;
  inventory: ServerInventory;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
}) {
  const { allocation } = server;
  const { elapsedMs, deny } = pool;
  const facts = node ? groupCapacityFacts(node.members, elapsedMs) : null;
  const history = useCapacityHistory({ server: node, facts, shown, onDenied: deny });
  return (
    <div className={DETAIL_COLUMN}>
      {allocation && (
        <SetupNeedsAttention
          allocation={allocation}
          hosts={allocationHosts(allocation, inventory.inventory)}
          operations={inventory.operations}
          onOperation={onOperation}
          onShowOperation={onShowOperation}
        />
      )}
      {node && facts ? (
        <>
          <Work node={node} facts={facts} hosts={inventory.inventory?.hosts ?? null} />
          <CapacityPanel sandboxes={facts.sandboxes} stale={facts.stale} {...history}>
            <Load node={node} facts={facts} />
          </CapacityPanel>
        </>
      ) : (
        !allocation && <NoNode server={server} pool={pool} />
      )}
      {allocation && (
        <ComputeResourcePanel
          section="details"
          allocation={allocation}
          source={
            inventory.catalog?.providers.find(({ id }) => id === allocation.provider_id)?.label
          }
          onSaved={() => undefined}
          onOperation={onOperation}
        />
      )}
    </div>
  );
}

/** What the server runs now, and why it takes no more. */
function Work({
  node: { host, members },
  facts,
  hosts,
}: {
  node: ServerNode;
  facts: HostGroupCapacity;
  /** The hosts of every server; null until they are read. */
  hosts: InventoryHost[] | null;
}) {
  const { launchError, newSandboxError } = concurrencyFacts(host);
  const { sandboxes } = facts;
  const own = hosts?.filter(({ host: name }) => members.some((member) => member.host === name));
  const explanation = [sandboxes.explanation, ...sandboxes.reasons.map(reasonLabel)]
    .filter(Boolean)
    .join(' ');
  return (
    <Facts label="Work" look="columns">
      <Fact label="Turns">
        <CapabilityCell cell={executionSlotsCell(host)} muted={facts.stale} />
        {launchError !== null && (
          <ErrorText as="span" role="alert" className="mt-1 block text-xs">
            {launchError}
          </ErrorText>
        )}
        {newSandboxError !== null && (
          <span role="alert" className="mt-1 block text-xs text-status-warning">
            {newSandboxError}
          </span>
        )}
      </Fact>
      <Fact label="Sandboxes">
        <Sandboxes count={own ? sandboxesOn(own) : null} />
      </Fact>
      <Fact label="Containers">
        <span
          title={explanation || undefined}
          className={sandboxes.staleOnly ? 'text-status-warning' : undefined}
        >
          {sandboxes.text}
        </span>
        {sandboxes.reasons.length > 0 && (
          <span className="mt-0.5 block text-xs text-status-warning">
            {sandboxes.reasons.map(reasonLabel).join(' · ')}
          </span>
        )}
      </Fact>
    </Facts>
  );
}

function Load({ node: { host }, facts }: { node: ServerNode; facts: HostGroupCapacity }) {
  const { capacity, stale } = facts;
  return (
    <Facts label="Load now" look="columns">
      <Fact label="CPU">
        <CapabilityCell
          cell={cpuCell(capacity)}
          muted={stale}
          meter={capacity?.cpu_percent ?? null}
          of="cpu"
        />
      </Fact>
      <Fact label="Memory">
        <CapabilityCell
          cell={memoryCell(capacity)}
          muted={stale}
          meter={capacity?.memory_used_percent ?? null}
          of="memory"
        />
      </Fact>
      <Fact label="Storage">
        <CapabilityCell
          cell={storageCell(capacity)}
          muted={stale}
          meter={capacity?.storage_used_percent ?? null}
          of="storage"
        />
        {/* A recommendation, not a refusal: this host takes untrusted work and gives each new
            sandbox an unbounded writable layer on the disk above. */}
        {host.untrusted_without_disk_quota && (
          <span
            role="status"
            title="This server runs untrusted sandboxes with no container disk quota, so one sandbox can fill the disk the others write to. Set Disk above 0 (needs Docker overlay2 on XFS with project quotas)."
            className="mt-1 block text-xs font-medium text-status-warning"
          >
            No container disk quota
          </span>
        )}
      </Fact>
    </Facts>
  );
}
