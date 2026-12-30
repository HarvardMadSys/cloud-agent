'use client';

import Link from 'next/link';
import { Fragment, useState, type ReactNode } from 'react';

import { Select } from '@/components/ui/Select';
import { SearchField } from '@/components/ui/SearchField';
import type { ComputeAllocation, ComputeCatalog, ComputeServerSnapshot } from '@/lib/api/compute';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { EmptyState } from '@/components/ui/EmptyState';
import { Bone } from '@/components/ui/Bone';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { useListPlace } from '@/components/features/admin/list/openedRow';

import { FILTER_ROW, Meter } from '../console';
import { Outlined, TableOutline } from '../outlines';
import { serverHref } from '../serverName';
import { inputClass } from './compute-ui';
import { leaseOutlook, tokenNeededAt } from './lease';
import { Lease, LiveState, Sandboxes, State } from './serverCells';
import { ServerDials, ServerDialsOutline } from './ServerDials';
import { nodeKey, type MenuOf, type ServerEntry, type ServerNodeEntry } from './serverEntry';
import type { LoadCell, ServerLoad } from './serverLoad';
import { useServersAsTable } from './serversView';
import {
  allocationHosts,
  allocationWords,
  existingServersInUse,
  existingServerStatus,
  existingServerWords,
  hostsStatus,
  isBeingCreated,
  isTerminalAllocation,
  sandboxesOn,
  serverStatus,
  serverWarning,
  stoppedCreation,
  takesNewSandboxes,
  type ComputeServerGroup,
  type InventoryHost,
} from './serverStatus';

export type { ComputeServerGroup } from './serverStatus';

const VIEWS = [
  { value: 'dials', label: 'Dials' },
  { value: 'table', label: 'Table' },
] as const;

const QUIET = 'text-muted';

/** The servers in either view. Back from the page of one returns to it. */
const Shown = ({ children }: { children: ReactNode }) => (
  <div {...useListPlace('admin:servers')}>{children}</div>
);

/** A measured share: a thin meter and the figure, or why there is no figure. */
function Load({
  cell,
  of,
  stale,
}: {
  cell: LoadCell | undefined;
  of: 'cpu' | 'memory';
  stale: boolean;
}) {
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
      <Meter share={cell.share} of={of} className="w-14 self-center" />
      {cell.text}
    </span>
  );
}

function LoadCells({ load }: { load: ServerLoad | null }) {
  return (
    <>
      <td
        className={`${DATA_TD} ${NUMERIC} whitespace-nowrap`}
        title={load?.slots.title ?? undefined}
      >
        {load ? load.slots.text : <span className={QUIET}>None</span>}
      </td>
      <td className={DATA_TD}>
        <Load cell={load?.cpu} of="cpu" stale={load?.stale ?? false} />
      </td>
      <td className={DATA_TD}>
        <Load cell={load?.memory} of="memory" stale={load?.stale ?? false} />
      </td>
    </>
  );
}

function ServerRow({ server, menuOf }: { server: ServerEntry; menuOf?: MenuOf }) {
  const { id, name, source, status, selected, sandboxes, load, lease, warning, warningHref } =
    server;
  const href = serverHref(id);
  return (
    <tr aria-label={name} data-row={id} className={DATA_ROW}>
      <th scope="row" className={`${DATA_TD} font-normal`}>
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <Link
            data-row-opener=""
            href={href}
            className="ui-focus-ring break-words rounded-sm text-sm font-medium text-foreground underline-offset-2 hover:text-accent hover:underline"
          >
            {name}
          </Link>
          <span className="text-xs text-secondary">{source}</span>
          {selected && (
            <span className="text-xs font-medium text-accent">New sandboxes start here</span>
          )}
        </div>
        {warning && (
          <p className="mt-1 text-xs text-status-warning">
            {warning}{' '}
            <Link
              data-row-opener=""
              href={warningHref ?? href}
              className="ui-focus-ring rounded-sm underline underline-offset-2"
            >
              {warningHref ? 'Open the account' : 'Review'}
            </Link>
          </p>
        )}
      </th>
      <td className={DATA_TD}>
        <LiveState read={status} />
      </td>
      <LoadCells load={load} />
      <td className={`${DATA_TD} ${NUMERIC}`}>
        <Sandboxes count={sandboxes} />
      </td>
      <td className={`${DATA_TD} ${NUMERIC}`}>
        <Lease lease={lease} />
      </td>
      {menuOf && <td className={`${DATA_TD} !py-0 text-right`}>{menuOf(id)}</td>}
    </tr>
  );
}

/** A machine of the group in the row above. */
function NodeRow({
  node,
  server,
  menus,
}: {
  node: ServerNodeEntry;
  server: ServerEntry;
  menus: boolean;
}) {
  const { name, status, load, sandboxes } = node;
  return (
    <tr
      aria-label={`${name}, ${server.name}`}
      data-row={nodeKey(server, node)}
      className={DATA_ROW}
    >
      <th scope="row" className={`${DATA_TD} !pl-8 font-normal`}>
        <Link
          data-row-opener=""
          href={serverHref(node.host ?? server.id)}
          className="ui-focus-ring break-words rounded-sm text-sm text-secondary underline-offset-2 hover:text-accent hover:underline"
        >
          {name}
        </Link>
      </th>
      <td className={DATA_TD}>
        <State label={status} />
      </td>
      <LoadCells load={load} />
      <td className={`${DATA_TD} ${NUMERIC}`}>
        <Sandboxes count={sandboxes} />
      </td>
      <td className={DATA_TD} />
      {menus && <td className={DATA_TD} />}
    </tr>
  );
}

function ServerTableHead({ menus }: { menus: boolean }) {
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
          Turns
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
        {menus && (
          <th scope="col" className={`${DATA_TH} w-14`}>
            <span className="sr-only">Actions</span>
          </th>
        )}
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

/** Where new sandboxes go and a few servers, while the servers are read. */
function ServerListOutline({ asTable }: { asTable: boolean }) {
  return (
    <div className="flex flex-col gap-4">
      <div className={FILTER_ROW}>
        <Bone className="h-8 w-72 max-w-full !rounded-lg [@media(pointer:coarse)]:h-11" />
        <div className="ml-auto max-sm:w-full">
          <Bone className="h-8 w-28 !rounded-lg [@media(pointer:coarse)]:h-11" />
        </div>
      </div>
      {asTable ? <ServerTableOutline /> : <ServerDialsOutline />}
    </div>
  );
}

/** Room for a name with its source, and for both counts of sandboxes, on one line. */
const TABLE_WIDTH = 'min-w-[960px]';

function ServerTableOutline() {
  return (
    <TableOutline
      className={TABLE_WIDTH}
      rows={3}
      // As high as the button of a server's menu, which is larger under a finger.
      row="h-[41px] last:h-10 [@media(pointer:coarse)]:h-[45px] [@media(pointer:coarse)]:last:h-11"
      columns={[
        { label: 'Server', bone: 'w-44' },
        { label: 'Status', bone: 'w-14' },
        { label: 'Turns', bone: 'w-8', end: true },
        { label: 'CPU', bone: 'w-20' },
        { label: 'Memory', bone: 'w-20' },
        { label: 'Sandboxes', bone: 'w-32', end: true },
        { label: 'Lease', bone: 'w-16', end: true },
        { bone: 'w-4', end: true },
      ]}
    />
  );
}

interface ListProps {
  /** A read the list is drawn from is still on its way. */
  loading?: boolean;
  /** Opens the servers out of use, at the far end of the filters. */
  removed?: ReactNode;
  allocations: ComputeAllocation[];
  inventory: ComputeServerSnapshot | null;
  catalog: ComputeCatalog | null;
  activeHost: string | null;
  serverGroups?: ComputeServerGroup[];
  /** Where new sandboxes go, shown at the start of the row the filters end. */
  placement?: ReactNode;
  /** The load of the server these hosts run, or null when none of them reports. */
  loadOf?: (hosts: string[]) => ServerLoad | null;
  menuOf?: MenuOf;
}

interface ListedServer extends ServerEntry {
  /** What the source filter knows it by. */
  provider: string;
  /** What the search looks in. */
  words: string;
}

/** The machines of a server that has several. */
function groupNodes(
  { nodes }: ComputeAllocation,
  hosts: InventoryHost[],
  loadOf: ListProps['loadOf'],
): ServerNodeEntry[] | undefined {
  if (nodes.length < 2) return undefined;
  const entry = (id: string, name: string, own: InventoryHost[], known: string[] = []) => {
    const ids = [...new Set([...known, ...own.map((host) => host.host)])];
    return {
      id,
      name,
      host: ids[0] ?? null,
      status: hostsStatus(own),
      sandboxes: sandboxesOn(own),
      load: loadOf?.(ids) ?? null,
      open: own.some(takesNewSandboxes),
    };
  };
  const placed = new Set<InventoryHost>();
  const machines = nodes.map((node) => {
    const own = hosts.filter(
      (host) => host.compute_node_id === node.id || node.hosts.includes(host.host),
    );
    own.forEach((host) => placed.add(host));
    return entry(node.id, node.name, own, node.hosts);
  });
  // A host of the server on none of its machines counts in the totals, so it has a line too.
  const others = hosts.filter((host) => !placed.has(host));
  return [
    ...machines,
    ...others.map((host) => ({ ...entry(host.host, host.host, [host]), apart: true })),
  ];
}

/**
 * What is wrong with a server. The token that its account needs comes before why its creation
 * stopped, and only that reason has the link to the account.
 */
function warningOf(
  allocation: ComputeAllocation,
  hosts: InventoryHost[],
  waits: boolean,
): Pick<ServerEntry, 'warning' | 'warningHref'> {
  const account = tokenNeededAt(allocation);
  if (!account) return { warning: serverWarning(allocation, hosts) };
  const needsToken = ({ code }: { code: string }) => code === 'credential_address_changed';
  const creation = stoppedCreation(allocation, hosts);
  // The creation says the same, and what to do with the server after that.
  if (creation?.blocked_reasons.some(needsToken))
    return { warning: serverWarning(allocation, hosts), warningHref: account };
  const why =
    waits && !creation
      ? 'Its lease is not renewed: its CloudLab account needs its token again.'
      : allocation.blocked_reasons.find(needsToken)?.message;
  return { warning: why, warningHref: account };
}

/** Every current server, managed ones first. */
function listedServers({
  allocations,
  inventory,
  catalog,
  activeHost,
  serverGroups,
  loadOf,
}: Pick<
  ListProps,
  'allocations' | 'inventory' | 'catalog' | 'activeHost' | 'serverGroups' | 'loadOf'
>): ListedServer[] {
  const current = allocations.filter((allocation) => !isTerminalAllocation(allocation));
  return [
    ...current.map((allocation) => {
      const hostIds = allocation.nodes.flatMap((node) => node.hosts);
      const hosts = allocationHosts(allocation, inventory);
      const provider = catalog?.providers.find(({ id }) => id === allocation.provider_id)?.label;
      const waits = leaseOutlook(allocation, null, Date.now()) === 'accountNeedsToken';
      return {
        provider: allocation.provider_id,
        words: allocationWords(allocation),
        id: allocation.id,
        name: allocation.name,
        source:
          allocation.provider_id === 'existing_ssh' ? 'SSH' : (provider ?? allocation.provider_id),
        status: () => serverStatus(allocation, hosts),
        selected:
          activeHost !== null &&
          (hostIds.includes(activeHost) || hosts.some((host) => host.host === activeHost)),
        sandboxes: sandboxesOn(hosts),
        load: loadOf?.([...hostIds, ...hosts.map((host) => host.host)]) ?? null,
        lease: allocation.expires_at
          ? { expiresAt: allocation.expires_at, nodes: allocation.nodes.length, waits }
          : undefined,
        ...warningOf(allocation, hosts, waits),
        open: hosts.some(takesNewSandboxes),
        making: isBeingCreated(allocation, hosts),
        nodes: groupNodes(allocation, hosts, loadOf),
      };
    }),
    ...existingServersInUse(current, inventory, serverGroups).map((server) => ({
      provider: 'unmanaged',
      words: existingServerWords(server),
      id: server.host,
      name: server.name,
      source: 'Existing server',
      status: () => existingServerStatus(server),
      selected: server.members.some((member) => member.host === activeHost),
      sandboxes: inventory && sandboxesOn(server.members),
      load: loadOf?.(server.members.map((member) => member.host)) ?? null,
      open: takesNewSandboxes(server),
      making: false,
    })),
  ];
}

export default function ComputeServerList({
  loading = false,
  removed,
  allocations,
  inventory,
  catalog,
  activeHost,
  serverGroups,
  placement,
  loadOf,
  menuOf,
}: ListProps) {
  const [search, setSearch] = useState('');
  const [providerFilter, setProviderFilter] = useState('');
  const [asTable, setAsTable] = useServersAsTable(useSignedInAccount());
  const servers = listedServers({
    allocations,
    inventory,
    catalog,
    activeHost,
    serverGroups,
    loadOf,
  });
  const shown = servers.filter(
    ({ provider, words }) =>
      (!providerFilter || provider === providerFilter) &&
      words.toLowerCase().includes(search.toLowerCase()),
  );
  const filtered = servers.length > 5 || Boolean(search || providerFilter);

  return (
    <Outlined
      name="admin:servers"
      loading={loading || (!inventory && !serverGroups)}
      label="Loading servers…"
      outline={<ServerListOutline asTable={asTable} />}
      className="flex flex-col gap-4"
    >
      <ListControls placement={placement}>
        {(servers.length > 0 || removed) && (
          <>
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
              </>
            )}
            {removed}
            {servers.length > 0 && (
              <SegmentedControl
                kind="pressed"
                label="View"
                items={VIEWS}
                value={asTable ? 'table' : 'dials'}
                onChange={(view) => setAsTable(view === 'table')}
              />
            )}
          </>
        )}
      </ListControls>
      <Shown>
        {shown.length === 0 ? (
          <EmptyState className="border-y border-border/60 py-10 text-center text-sm">
            {search || providerFilter
              ? 'No matching servers.'
              : removed
                ? 'No servers in use.'
                : 'Add your first server to run sandboxes.'}
          </EmptyState>
        ) : asTable ? (
          <TableScroll label="Servers table">
            <table aria-label="Server inventory" className={`${DATA_TABLE} ${TABLE_WIDTH}`}>
              <ServerTableHead menus={menuOf !== undefined} />
              <tbody>
                {shown.map((server) => (
                  <Fragment key={server.id}>
                    <ServerRow server={server} menuOf={menuOf} />
                    {server.nodes?.map((node) => (
                      <NodeRow
                        key={node.id}
                        node={node}
                        server={server}
                        menus={menuOf !== undefined}
                      />
                    ))}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </TableScroll>
        ) : (
          <ServerDials servers={shown} menuOf={menuOf} />
        )}
      </Shown>
    </Outlined>
  );
}
