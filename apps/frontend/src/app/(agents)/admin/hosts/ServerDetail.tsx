'use client';

// One server's panel as a detail view: its facts, its hosts, its access and
// its removal as sections under one another, with Lease and Activity beside
// them as views. The page owns what is read and which view shows.

import type { ReactNode } from 'react';

import { TabStrip } from '@/components/ui/TabStrip';
import type {
  ComputeAllocation,
  ComputeCatalog,
  ComputeConnection,
  ComputeOperation,
} from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';
import { BackLink } from '@/components/ui/BackLink';

import ComputeResourcePanel from './ComputeResourcePanel';
import RemoveComputeServer from './RemoveComputeServer';
import ServerAccess from './ServerAccess';
import { ServerActivity, SetupNeedsAttention } from './ServerOperations';
import { buttonClass, dangerClass } from './compute-ui';
import { isTerminalAllocation } from './serverStatus';

export type ServerTab = 'overview' | 'lease' | 'activity' | 'access' | 'retire' | 'remove';

export interface ServerRelease {
  label: string;
  onSelect: () => void;
}

const TAB_LABELS = { overview: 'Overview', lease: 'Lease', activity: 'Activity' } as const;

/** What the page says after an action on one of this server's hosts. */
export function HostFeedback({ notice }: { notice?: string | null }) {
  return notice ? (
    <p role="status" className="mb-4 text-sm leading-6 text-secondary">
      {notice}
    </p>
  ) : null;
}

/**
 * Removal comes last, usually after a release, so both stay in view on the
 * server itself and not only in its actions menu.
 */
export function RemovalSection({
  hint,
  release,
  onRemove,
}: {
  hint: string;
  release?: ServerRelease;
  onRemove: () => void;
}) {
  return (
    <Section level={3} title="Remove from inventory">
      <p className="py-2 text-sm leading-6 text-secondary">{hint}</p>
      <div className="flex flex-wrap gap-2">
        {release && (
          <button type="button" className={buttonClass} onClick={release.onSelect}>
            {release.label}
          </button>
        )}
        <button type="button" className={dangerClass} onClick={onRemove}>
          Remove server
        </button>
      </div>
    </Section>
  );
}

/** The way back from a view opened from the overview. */
function BackToOverview({ onBack }: { onBack: () => void }) {
  return (
    <div className="mb-4 flex">
      <BackLink onClick={onBack}>Overview</BackLink>
    </div>
  );
}

/** Whether a blocked move that can be cancelled is why the release is not offered. */
function moveHoldsRelease(allocation: ComputeAllocation): boolean {
  return (
    allocation.rotation?.last?.state === 'blocked' &&
    allocation.desired_state !== 'absent' &&
    !isTerminalAllocation(allocation)
  );
}

function removalHint(allocation: ComputeAllocation, release: ServerRelease | undefined): string {
  if (!release && moveHoldsRelease(allocation)) {
    return 'This server cannot be released while the move of its Host to a replacement node is blocked. Retry or cancel the move in Activity first. If the creation of the replacement is not confirmed, resolve that acquisition before you cancel the move.';
  }
  if (!release) return 'Delete this server and its records from the inventory.';
  return allocation.provider_id === 'existing_ssh'
    ? 'Disconnect the server first, then remove its records. The machine and its files stay intact.'
    : 'Release the cloud resource first, then remove its records.';
}

export default function ServerDetail({
  allocation,
  allocations,
  catalog,
  connections,
  operations,
  activity,
  tab,
  onTab,
  release,
  placement,
  hostControls,
  onOperation,
  onShowOperation,
  onConnectionSaved,
  onPolicySaved,
  onRemoved,
  onPartialRemoval,
}: {
  allocation: ComputeAllocation;
  allocations: ComputeAllocation[];
  catalog: ComputeCatalog | null;
  connections: ComputeConnection[];
  /** Every operation read, for the setup that stopped. */
  operations: ComputeOperation[];
  /** The operations the Activity view lists. */
  activity: ComputeOperation[];
  tab: ServerTab;
  onTab: (tab: ServerTab) => void;
  release?: ServerRelease;
  /** Whether new sandboxes go to this server, or the buttons that send them there. */
  placement: ReactNode;
  /** The server's hosts, with their capacity and settings. */
  hostControls: ReactNode;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
  onConnectionSaved: (connection: ComputeConnection) => void;
  onPolicySaved: (allocation: ComputeAllocation) => void;
  onRemoved: () => void;
  onPartialRemoval: () => void;
}) {
  const hasLease = allocation.allowed_actions.some((action) =>
    ['policy', 'extend'].includes(action),
  );
  const tabs = (['overview', 'lease', 'activity'] as const).filter(
    (item) => item !== 'lease' || hasLease,
  );
  const hasHosts = allocation.nodes.some((node) => node.hosts.length);
  return (
    <>
      <TabStrip
        kind="pressed"
        landmark
        label="Server sections"
        items={tabs.map((item) => ({ value: item, label: TAB_LABELS[item] }))}
        current={tab}
        onChange={onTab}
        className="mb-5"
      />
      <div hidden={tab !== 'overview'}>
        <div className="flex flex-col gap-8">
          <SetupNeedsAttention
            allocation={allocation}
            operations={operations}
            onOperation={onOperation}
            onShowOperation={onShowOperation}
          />
          <ComputeResourcePanel
            section="details"
            allocation={allocation}
            onSaved={() => undefined}
            onOperation={onOperation}
          />
          {(placement || hasHosts) && (
            <Section level={3} title="Hosts">
              {placement ? (
                <div className="flex flex-wrap items-center gap-2 py-2 text-sm">{placement}</div>
              ) : null}
              {hasHosts && hostControls}
            </Section>
          )}
          {catalog && (
            <Section
              level={3}
              title="Access"
              actions={
                <button type="button" className={buttonClass} onClick={() => onTab('access')}>
                  Access settings
                </button>
              }
            >
              <p className="py-2 text-sm leading-6 text-secondary">
                The account and SSH key this server uses.
              </p>
            </Section>
          )}
          <RemovalSection
            hint={removalHint(allocation, release)}
            release={release}
            onRemove={() => onTab('remove')}
          />
        </div>
      </div>
      {(tab === 'access' || tab === 'retire' || tab === 'remove') && (
        <BackToOverview onBack={() => onTab('overview')} />
      )}
      <div hidden={tab !== 'access'}>
        {catalog && (
          <ServerAccess
            key={allocation.id}
            allocation={allocation}
            allocations={allocations}
            catalog={catalog}
            connections={connections}
            onSaved={onConnectionSaved}
          />
        )}
      </div>
      <div hidden={tab !== 'retire'}>
        <ComputeResourcePanel
          section="retire"
          allocation={allocation}
          onSaved={() => undefined}
          onOperation={onOperation}
        />
      </div>
      {tab === 'remove' && (
        <RemoveComputeServer
          key={allocation.id}
          name={allocation.name}
          allocation={allocation}
          onRemoved={onRemoved}
          onPartialRemoval={onPartialRemoval}
          onCancel={() => onTab('overview')}
          onShowActivity={() => onTab('activity')}
          release={release}
        />
      )}
      <div hidden={tab !== 'lease'}>
        <ComputeResourcePanel
          key={allocation.id}
          section="lease"
          allocation={allocation}
          onOperation={onOperation}
          onSaved={onPolicySaved}
        />
      </div>
      <div hidden={tab !== 'activity'}>
        <ServerActivity
          allocationId={allocation.id}
          operations={activity}
          onOpen={onShowOperation}
        />
      </div>
    </>
  );
}
