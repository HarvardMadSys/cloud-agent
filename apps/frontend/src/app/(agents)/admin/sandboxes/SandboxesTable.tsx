'use client';

import Link from 'next/link';
import { Fragment, memo, useState } from 'react';

import { conversationHref } from '@/lib/api/adminConversations';
import type { ServerName } from '@/lib/api/serverNames';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';
import { TableDetailRow } from '@/components/ui/TableDetailRow';

import { AccountName } from '../accountNames';
import { TableOutline } from '../outlines';
import { HostName } from '../serverNames';
import { BUTTON } from '../shared';
import { workplaceName, workplaceTitle } from '../workplace';
import type { SandboxSort, SandboxSortKey } from './inventory';
import { finiteMetric } from '@/lib/metricFormat';

import { formatBytes, formatCpu, type SandboxObservation } from './present';
import { SandboxIncidentBadge } from './SandboxIncidentBadge';
import {
  LiveSandboxManagement,
  ResourceCell,
  ResourceSampleAge,
  SandboxAgeCell,
  SandboxDetails,
} from './SandboxLiveValues';
import { SandboxStatus } from './SandboxStatus';
import { SortMark } from '@/components/ui/SortMark';

//: A row's own actions: quiet, so the table reads as rows.
const ROW_ACTION = 'ui-button ui-button-ghost px-2 text-secondary';
const SMALL = 'block text-xs text-secondary';

const COLUMNS: { label: string; key?: SandboxSortKey; numeric?: boolean; hidden?: boolean }[] = [
  { label: 'Sandbox / session', key: 'name' },
  { label: 'Owner', key: 'owner' },
  { label: 'Host', key: 'host' },
  { label: 'Activity / agent', key: 'activity' },
  { label: 'CPU', key: 'cpu' },
  { label: 'Memory', key: 'memory' },
  { label: 'Sessions', key: 'sessions', numeric: true },
  { label: 'Last activity', key: 'last_activity', numeric: true },
  { label: 'Host heartbeat', key: 'heartbeat', numeric: true },
  // The column of row actions has a name only a screen reader needs.
  { label: 'Stats', hidden: true },
];

function ariaSort(sort: SandboxSort, key?: SandboxSortKey) {
  if (!key || sort.key !== key) return undefined;
  return sort.direction === 'asc' ? 'ascending' : 'descending';
}

/** The table's outline while the sandboxes are read. */
export function SandboxesTableOutline() {
  return (
    <TableOutline
      className="min-w-[1080px]"
      rows={3}
      row="h-[89px] last:h-[88px]"
      columns={[
        { bone: 'w-3' },
        ...COLUMNS.map(({ label, numeric, hidden }, index) => ({
          label: hidden ? null : label,
          bone: index === 0 ? 'w-48' : 'w-16',
          lines: index === 0 ? 3 : numeric ? 1 : 2,
          end: numeric,
        })),
      ]}
    />
  );
}

export function SandboxesTable({
  sandboxes,
  sort,
  onSort,
  autoRefresh,
  onDenied,
  onChanged,
  selectedIds,
  selectionDisabled,
  onSelect,
  onSelectAll,
  servers,
}: {
  servers: Map<string, ServerName>;
  sandboxes: SandboxObservation[];
  sort: SandboxSort;
  onSort: (key: SandboxSortKey) => void;
  autoRefresh: boolean;
  onDenied: () => void;
  onChanged: () => void;
  selectedIds: Set<string>;
  selectionDisabled: boolean;
  onSelect: (id: string, checked: boolean) => void;
  onSelectAll: (checked: boolean) => void;
}) {
  const allSelected = sandboxes.every(({ sandbox }) => selectedIds.has(sandbox.id));
  const someSelected = sandboxes.some(({ sandbox }) => selectedIds.has(sandbox.id));
  return (
    <TableScroll label="Sandboxes table" container>
      <table className={`${DATA_TABLE} min-w-[1080px]`}>
        <caption className="sr-only">Sandboxes across users and hosts</caption>
        <thead>
          <tr>
            <th scope="col" className={`${DATA_TH} w-9`}>
              <input
                type="checkbox"
                aria-label="Select all visible sandboxes"
                checked={allSelected}
                disabled={selectionDisabled}
                ref={(input) => {
                  if (input) input.indeterminate = someSelected && !allSelected;
                }}
                onChange={(event) => onSelectAll(event.target.checked)}
              />
            </th>
            {COLUMNS.map(({ label, key, numeric, hidden }) => (
              <th
                key={label}
                scope="col"
                aria-sort={ariaSort(sort, key)}
                className={`${DATA_TH} ${numeric ? 'text-right' : ''}`}
              >
                {key ? (
                  <button
                    type="button"
                    aria-label={`Sort by ${label}`}
                    onClick={() => onSort(key)}
                    className="ui-focus-ring inline-flex items-center gap-1 rounded py-1 transition-colors hover:text-foreground"
                  >
                    {label}
                    <SortMark direction={sort.key === key ? sort.direction : undefined} />
                  </button>
                ) : (
                  <span className={hidden ? 'sr-only' : undefined}>{label}</span>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sandboxes.map((observation) => (
            <SandboxRow
              key={observation.sandbox.id}
              observation={observation}
              autoRefresh={autoRefresh}
              onDenied={onDenied}
              onChanged={onChanged}
              selected={selectedIds.has(observation.sandbox.id)}
              selectionDisabled={selectionDisabled}
              onSelect={onSelect}
              server={servers.get(observation.sandbox.host)}
            />
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

/** The sandbox's name, which opens its details, with what identifies it under it. */
function SandboxIdentity({
  observation,
  expanded,
  detailId,
  onToggle,
}: {
  observation: SandboxObservation;
  expanded: boolean;
  detailId: string;
  onToggle: () => void;
}) {
  const { sandbox } = observation;
  const container = `Container: ${sandbox.container_name}${sandbox.container_id ? ` (${sandbox.container_id})` : ''}`;
  return (
    <th scope="row" className={`${DATA_TD} max-w-[17rem] font-normal`}>
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={detailId}
        onClick={onToggle}
        title={sandbox.origin_thread_id}
        className="ui-focus-ring block max-w-full truncate rounded text-left font-medium text-foreground hover:underline"
      >
        {sandbox.title ?? sandbox.origin_thread_id}
      </button>
      <span className={`${SMALL} truncate`}>
        <span title={workplaceTitle(sandbox)}>{sandbox.repo ?? workplaceName(sandbox)}</span>
        {' · '}
        <span className="font-mono" title={container}>
          {sandbox.id}
        </span>
      </span>
      <span className={`${SMALL} truncate font-mono`} title={sandbox.container_id ?? undefined}>
        {sandbox.container_name}
      </span>
      {sandbox.archived_at && (
        <span className="block text-xs text-status-warning">Removed from inventory</span>
      )}
      <SandboxIncidentBadge sandbox={sandbox} />
    </th>
  );
}

/** CPU and memory in use, each with a thin bar for its share of the limit. */
function ResourceCells({ observation, name }: { observation: SandboxObservation; name: string }) {
  const { sandbox } = observation;
  const usage = sandbox.resource_usage;
  const parsedQuota = sandbox.cpu_limit.trim() ? Number(sandbox.cpu_limit) : NaN;
  return (
    <>
      <td className={DATA_TD}>
        <ResourceCell
          value={usage?.cpu_cores}
          limit={finiteMetric(parsedQuota)}
          formatted={formatCpu(usage?.cpu_cores)}
          label={`CPU quota for ${name}`}
        />
        <span className={`${SMALL} whitespace-nowrap`}>{sandbox.cpu_limit} CPU quota</span>
      </td>
      <td className={DATA_TD}>
        <ResourceCell
          value={usage?.memory_bytes}
          limit={usage?.memory_limit_bytes}
          formatted={formatBytes(usage?.memory_bytes)}
          label={`Memory limit for ${name}`}
        />
        <span className={`${SMALL} whitespace-nowrap`}>
          {finiteMetric(usage?.memory_limit_bytes) !== null
            ? `${formatBytes(usage?.memory_limit_bytes)} reported limit`
            : `${sandbox.memory_limit} configured`}
        </span>
        {usage && <ResourceSampleAge observation={observation} />}
      </td>
    </>
  );
}

function SandboxRowView({
  observation,
  autoRefresh,
  onDenied,
  onChanged,
  selected,
  selectionDisabled,
  onSelect,
  server,
}: {
  observation: SandboxObservation;
  autoRefresh: boolean;
  onDenied: () => void;
  onChanged: () => void;
  selected: boolean;
  selectionDisabled: boolean;
  onSelect: (id: string, checked: boolean) => void;
  /** The server Admin → Servers shows for this sandbox's host, if one claims it. */
  server?: ServerName;
}) {
  const [expanded, setExpanded] = useState(false);
  const { sandbox } = observation;
  const name = sandbox.title ?? sandbox.origin_thread_id;
  const detailId = `sandbox-stats-${sandbox.id}`;
  const toggle = () => setExpanded((value) => !value);
  return (
    <Fragment>
      <tr className={expanded ? '' : DATA_ROW}>
        <td className={DATA_TD}>
          <input
            type="checkbox"
            aria-label={`Select sandbox ${sandbox.id}`}
            checked={selected}
            disabled={selectionDisabled}
            onChange={(event) => onSelect(sandbox.id, event.target.checked)}
          />
        </td>
        <SandboxIdentity
          observation={observation}
          expanded={expanded}
          detailId={detailId}
          onToggle={toggle}
        />
        <td className={`${DATA_TD} max-w-40 text-xs text-secondary`}>
          <AccountName id={sandbox.user_id} />
        </td>
        <td className={`${DATA_TD} max-w-32`}>
          <HostName host={sandbox.host} server={server} className="text-foreground" />
        </td>
        <td className={`${DATA_TD} whitespace-nowrap`}>
          <SandboxStatus sandbox={sandbox} />
          <span className={SMALL}>
            <span>{sandbox.runtime_id}</span>
            {sandbox.runtime_version && (
              <>
                {' '}
                <span>{sandbox.runtime_version}</span>
              </>
            )}
          </span>
        </td>
        <ResourceCells observation={observation} name={name} />
        <td className={`${DATA_TD} ${NUMERIC}`}>{sandbox.member_count}</td>
        <SandboxAgeCell observation={observation} value={sandbox.last_activity_at} />
        <SandboxAgeCell
          observation={observation}
          value={sandbox.host_last_heartbeat_at}
          heartbeat
        />
        <td className={DATA_TD}>
          <div className="flex flex-col items-end">
            <Link
              href={`/admin/sandboxes/${encodeURIComponent(sandbox.id)}`}
              className={ROW_ACTION}
              aria-label={`View trajectory for ${name}`}
            >
              Trajectory
            </Link>
            <button
              type="button"
              aria-expanded={expanded}
              aria-controls={detailId}
              aria-label={`${expanded ? 'Hide' : 'Show'} details for ${name}`}
              className={ROW_ACTION}
              onClick={toggle}
            >
              {expanded ? 'Hide' : 'Details'}
            </button>
          </div>
        </td>
      </tr>
      <TableDetailRow
        open={expanded}
        columns={11}
        className="border-b border-border bg-surface-hover/50 px-4 py-4"
      >
        {() => (
          // As wide as the table's box, not the table, so nothing in it is scrolled away.
          <div id={detailId} className="sticky left-4 max-w-[calc(100cqw-2rem)]">
            <Link
              href={conversationHref(sandbox.origin_thread_id)}
              className={`${BUTTON} mb-4`}
              aria-label={`View origin session for ${name}`}
            >
              View origin session
            </Link>
            <SandboxDetails id={`${detailId}-resources`} observation={observation} />
            <LiveSandboxManagement
              sandboxId={sandbox.id}
              autoRefresh={autoRefresh}
              onDenied={onDenied}
              onChanged={onChanged}
            />
          </div>
        )}
      </TableDetailRow>
    </Fragment>
  );
}

const SandboxRow = memo(SandboxRowView);
