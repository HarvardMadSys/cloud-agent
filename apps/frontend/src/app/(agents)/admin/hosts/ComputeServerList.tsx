'use client';

import { StatusText } from '@/components/ui/StatusText';
import { useState, type ReactNode } from 'react';

import { Select } from '@/components/ui/Select';
import { MoreIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import type { ComputeAllocation, ComputeCatalog, ComputeServerSnapshot } from '@/lib/api/compute';
import { useLiveClock } from '@/lib/liveClock';
import { EmptyState } from '@/components/ui/EmptyState';
import { Bone } from '@/components/ui/Bone';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { FILTER_ROW, FINE_PRINT, Meter } from '../console';
import { Outlined, TableOutline } from '../outlines';
import { timeTitle } from '../shared';
import { buttonClass, inputClass, remainingTime } from './compute-ui';
import type { LoadCell, ServerLoad } from './serverLoad';
import {
  allocationHosts,
  existingServers as listExistingServers,
  existingServerStatus,
  isTerminalAllocation,
  serverStatus,
  type ComputeServerGroup,
} from './serverStatus';

export type { ComputeServerGroup } from './serverStatus';

/** A server's status in words, with its dot: green online, grey gone, amber anything between. */
export function State({ label }: { label: string }) {
  const ready = label === 'Online' || label === 'online';
  const inactive = ['Disconnected', 'Not created', 'Released', 'disabled'].includes(label);
  return (
    <StatusText tone={ready ? 'success' : inactive ? 'neutral' : 'warning'}>
      {label.charAt(0).toUpperCase() + label.slice(1)}
    </StatusText>
  );
}

/** A `State` whose words may say how long ago something started. */
export function LiveState({ read }: { read: () => string }) {
  return <State label={useLiveClock(read)} />;
}

const QUIET = 'text-muted';

/** A measured share: a thin meter and the figure, or why there is no figure. */
function Load({ cell, stale }: { cell: LoadCell | undefined; stale: boolean }) {
  if (!cell || cell.share === null) {
    return (
      <span className={QUIET} title={cell?.title ?? undefined}>
        {cell?.text ?? 'Not measured'}
      </span>
    );
  }
  return (
    <span
      className={`inline-flex items-baseline gap-2 whitespace-nowrap tabular-nums ${stale ? QUIET : ''}`}
      title={cell.title ?? undefined}
    >
      <Meter share={cell.share} className="w-14 self-center" />
      {cell.text}
    </span>
  );
}

function LeaseEnd({ expiresAt }: { expiresAt: string }) {
  const ending = useLiveClock(() => Date.parse(expiresAt) - Date.now() < 3_600_000);
  const text = useLiveClock(() => remainingTime(expiresAt).replace(' remaining', ' left'));
  return (
    <span className={ending ? 'text-status-warning' : ''} title={timeTitle(expiresAt)}>
      {text}
    </span>
  );
}

/** When a lease ends, in amber during its last hour; "None" for a server without one. */
function Lease({ lease }: { lease?: { expiresAt: string; nodes: number } }) {
  if (!lease) return <span className={QUIET}>None</span>;
  return (
    <span className="whitespace-nowrap">
      <LeaseEnd expiresAt={lease.expiresAt} />
      {lease.nodes > 1 && <span className={QUIET}> · {lease.nodes} nodes</span>}
    </span>
  );
}

function ServerRow({
  name,
  source,
  status,
  selected,
  sandboxes,
  load,
  lease,
  warning,
  onManage,
}: {
  name: string;
  source: string;
  status: () => string;
  selected: boolean;
  sandboxes: number | null;
  load: ServerLoad | null;
  lease?: { expiresAt: string; nodes: number };
  warning?: string;
  onManage?: () => void;
}) {
  return (
    <tr aria-label={name} className={DATA_ROW}>
      <th scope="row" className={`${DATA_TD} font-normal`}>
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <button
            type="button"
            className="break-words text-left text-sm font-medium text-foreground underline-offset-2 hover:text-accent hover:underline disabled:cursor-default disabled:hover:no-underline disabled:hover:text-foreground"
            disabled={!onManage}
            onClick={onManage}
          >
            {name}
          </button>
          <span className="text-xs text-secondary">{source}</span>
          {selected && <span className="text-xs font-medium text-accent">Current target</span>}
        </div>
        {warning && (
          <p className="mt-1 text-xs text-status-warning">
            {warning}{' '}
            <button type="button" className="underline underline-offset-2" onClick={onManage}>
              Review
            </button>
          </p>
        )}
      </th>
      <td className={DATA_TD}>
        <LiveState read={status} />
      </td>
      <td
        className={`${DATA_TD} ${NUMERIC} whitespace-nowrap`}
        title={load?.slots.title ?? undefined}
      >
        {load ? load.slots.text : <span className={QUIET}>None</span>}
      </td>
      <td className={DATA_TD}>
        <Load cell={load?.cpu} stale={load?.stale ?? false} />
      </td>
      <td className={DATA_TD}>
        <Load cell={load?.memory} stale={load?.stale ?? false} />
      </td>
      <td className={`${DATA_TD} ${NUMERIC}`}>{sandboxes}</td>
      <td className={`${DATA_TD} ${NUMERIC}`}>
        <Lease lease={lease} />
      </td>
      <td className={`${DATA_TD} w-px py-0 pr-0 text-right`}>
        {onManage && (
          <button
            type="button"
            aria-label={`Manage ${name}`}
            title="Server details"
            className="ui-icon-button ui-button-ghost shrink-0 text-muted"
            onClick={onManage}
          >
            <MoreIcon size={20} />
          </button>
        )}
      </td>
    </tr>
  );
}

function ServerTableHead() {
  return (
    <thead>
      <tr>
        <th scope="col" className={DATA_TH}>
          Server
        </th>
        <th scope="col" className={DATA_TH}>
          Status
        </th>
        <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
          Slots
        </th>
        <th scope="col" className={DATA_TH}>
          CPU
        </th>
        <th scope="col" className={DATA_TH}>
          Memory
        </th>
        <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
          Sandboxes
        </th>
        <th scope="col" className={`${DATA_TH} ${NUMERIC}`}>
          Lease
        </th>
        <th scope="col" className={DATA_TH}>
          <span className="sr-only">Details</span>
        </th>
      </tr>
    </thead>
  );
}

/** Server sources to filter by: every provider, then servers added by hand. */
function sourceOptions(catalog: ComputeCatalog | null) {
  return [
    { value: '', label: 'All sources' },
    ...(catalog?.providers ?? []).map((provider) => ({
      value: provider.id,
      label: provider.label,
    })),
    { value: 'unmanaged', label: 'Existing server' },
  ];
}

/** One row over the table: where new sandboxes go, and the filters at its far end. */
function ListControls({ placement, children }: { placement: ReactNode; children: ReactNode }) {
  if (!placement && !children) return null;
  return (
    <div className={FILTER_ROW}>
      {placement}
      {children && (
        <div className="ml-auto flex flex-wrap items-center gap-x-3 gap-y-2 max-sm:w-full">
          {children}
        </div>
      )}
    </div>
  );
}

function ReleasedToggle({
  count,
  shown,
  onChange,
}: {
  count: number;
  shown: boolean;
  onChange: (shown: boolean) => void;
}) {
  if (count === 0) return null;
  return (
    <button
      type="button"
      aria-pressed={shown}
      className={buttonClass}
      onClick={() => onChange(!shown)}
    >
      {shown ? 'Hide released' : `Show released (${count})`}
    </button>
  );
}

/** Where new sandboxes go and a short table, while the servers are read. */
function ServerListOutline() {
  return (
    <div className="flex flex-col gap-4">
      <Bone className="h-8 w-72 max-w-full !rounded-lg [@media(pointer:coarse)]:h-11" />
      <TableOutline
        className="min-w-[880px]"
        rows={3}
        row="h-[53px] last:h-[52px]"
        columns={[
          { label: 'Server', bone: 'w-44' },
          { label: 'Status', bone: 'w-14' },
          { label: 'Slots', bone: 'w-8', end: true },
          { label: 'CPU', bone: 'w-20' },
          { label: 'Memory', bone: 'w-20' },
          { label: 'Sandboxes', bone: 'w-6', end: true },
          { label: 'Lease', bone: 'w-16', end: true },
          { bone: 'w-5' },
        ]}
      />
    </div>
  );
}

export default function ComputeServerList({
  loading = false,
  footer,
  allocations,
  inventory,
  catalog,
  activeHost,
  onManage,
  onManageHosts,
  serverGroups,
  placement,
  loadOf,
}: {
  /** A read the list is drawn from is still on its way. */
  loading?: boolean;
  /** What the page adds under the list. */
  footer?: ReactNode;
  allocations: ComputeAllocation[];
  inventory: ComputeServerSnapshot | null;
  catalog: ComputeCatalog | null;
  activeHost: string | null;
  onManage: (id: string) => void;
  onManageHosts?: (hosts: string[], name: string) => void;
  serverGroups?: ComputeServerGroup[];
  /** Where new sandboxes go, shown at the start of the row the filters end. */
  placement?: ReactNode;
  /** The load of the server these hosts run, or null when none of them reports. */
  loadOf?: (hosts: string[]) => ServerLoad | null;
}) {
  const [search, setSearch] = useState('');
  const [providerFilter, setProviderFilter] = useState('');
  const [showReleased, setShowReleased] = useState(false);
  const currentAllocations = allocations.filter((allocation) => !isTerminalAllocation(allocation));
  const releasedCount = allocations.length - currentAllocations.length;
  const existingServers = listExistingServers(currentAllocations, inventory, serverGroups);
  const matches = (text: string) => text.toLowerCase().includes(search.toLowerCase());
  const shownAllocations = (showReleased ? allocations : currentAllocations).filter(
    (allocation) =>
      (!providerFilter || allocation.provider_id === providerFilter) &&
      matches(
        [
          allocation.name,
          allocation.external_id,
          ...allocation.nodes.flatMap((node) => [node.name, ...node.hosts]),
        ].join(' '),
      ),
  );
  const shownExisting = existingServers.filter(
    (host) =>
      (!providerFilter || providerFilter === 'unmanaged') &&
      matches([host.name, ...host.members.map((member) => member.host)].join(' ')),
  );

  const filtered =
    currentAllocations.length + existingServers.length > 5 ||
    releasedCount > 0 ||
    Boolean(search || providerFilter);

  return (
    <Outlined
      name="admin:servers"
      loading={loading || (!inventory && !serverGroups)}
      label="Loading servers…"
      outline={<ServerListOutline />}
      className="flex flex-col gap-4"
    >
      <ListControls placement={placement}>
        {filtered && (
          <>
            <SearchField
              label="Search servers"
              placeholder="Find a server…"
              value={search}
              onChange={setSearch}
              className="w-full sm:w-52"
            />
            <Select
              aria-label="Filter server source"
              className={`${inputClass} sm:!w-44`}
              value={providerFilter}
              onValueChange={setProviderFilter}
              options={sourceOptions(catalog)}
            />
            <ReleasedToggle count={releasedCount} shown={showReleased} onChange={setShowReleased} />
          </>
        )}
      </ListControls>
      {shownAllocations.length + shownExisting.length === 0 ? (
        <EmptyState className="border-y border-border/60 py-10 text-center text-sm">
          {search || providerFilter
            ? 'No matching servers.'
            : releasedCount > 0 && !showReleased
              ? 'No active servers. Released servers are hidden.'
              : 'Add your first server to run sandboxes.'}
        </EmptyState>
      ) : (
        <TableScroll label="Servers table">
          <table aria-label="Server inventory" className={`${DATA_TABLE} min-w-[880px]`}>
            <ServerTableHead />
            <tbody>
              {shownAllocations.map((allocation) => {
                const terminal = isTerminalAllocation(allocation);
                const hostIds = allocation.nodes.flatMap((node) => node.hosts);
                const hosts = allocationHosts(allocation, inventory);
                const providerName =
                  catalog?.providers.find((provider) => provider.id === allocation.provider_id)
                    ?.label ?? allocation.provider_id;
                return (
                  <ServerRow
                    key={allocation.id}
                    name={allocation.name}
                    source={allocation.provider_id === 'existing_ssh' ? 'SSH' : providerName}
                    status={() => serverStatus(allocation, hosts)}
                    selected={
                      activeHost !== null &&
                      (hostIds.includes(activeHost) ||
                        hosts.some((host) => host.host === activeHost))
                    }
                    sandboxes={hosts.reduce((total, host) => total + host.retained_groups, 0)}
                    load={loadOf?.([...hostIds, ...hosts.map((host) => host.host)]) ?? null}
                    lease={
                      !terminal && allocation.expires_at
                        ? { expiresAt: allocation.expires_at, nodes: allocation.nodes.length }
                        : undefined
                    }
                    warning={terminal ? undefined : allocation.blocked_reasons[0]?.message}
                    onManage={() => onManage(allocation.id)}
                  />
                );
              })}
              {shownExisting.map((host) => {
                const memberIds = host.members.map((member) => member.host);
                const manage = onManageHosts
                  ? () => onManageHosts(memberIds, host.name)
                  : undefined;
                return (
                  <ServerRow
                    key={host.host}
                    name={host.name}
                    source="Existing server"
                    status={() => existingServerStatus(host)}
                    selected={host.members.some((member) => member.host === activeHost)}
                    sandboxes={inventory ? host.retained_groups : null}
                    load={loadOf?.(memberIds) ?? null}
                    onManage={manage}
                  />
                );
              })}
            </tbody>
          </table>
        </TableScroll>
      )}
      <p className={FINE_PRINT}>
        A server’s name opens its details: slot setting, capacity history, per-server sandbox
        settings, lease, access and removal.
      </p>
      <div className="mt-2 empty:hidden">{footer}</div>
    </Outlined>
  );
}
