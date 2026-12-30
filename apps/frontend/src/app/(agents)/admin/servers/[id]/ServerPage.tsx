'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { BackLink } from '@/components/ui/BackLink';
import { useDrawn } from '@/components/ui/BelowRead';
import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import { TabStrip } from '@/components/ui/TabStrip';
import type { HostSettingDefinition } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';

import { AdminPage } from '../../AdminPage';
import { auditHref } from '../../audit/filters';
import { DETAIL_LINK, DetailLines, Notice } from '../../console';
import { StaleReadNote } from '../../hosts/StaleReadNote';
import InventoryUnread from '../../hosts/InventoryUnread';
import { useHostActions, type HostActions } from '../../hosts/useHostActions';
import { useRunnerPool, type RunnerPool } from '../../hosts/useRunnerPool';
import { useServerInventory, type ServerInventory } from '../../hosts/useServerInventory';
import { GroupOutline, Outlined } from '../../outlines';
import { ReadNotice } from '../../ReadNotice';
import { SERVER_TABS, SERVERS_HREF, serverHref, type ServerTab } from '../../serverName';
import { AdminRequired } from '../../shared';
import { HistoryTab } from './HistoryTab';
import { LeaseTab } from './LeaseTab';
import { NodeBar } from './NodeBar';
import { findServer, namesOf, serverNodes, withPool, type OneServer } from './oneServer';
import { OverviewTab } from './OverviewTab';
import { ServerDialogs, type ServerDialog } from './ServerDialogs';
import { ServerHead } from './ServerHead';
import { ServerValues } from './ServerValues';
import { SettingsTab } from './SettingsTab';

/** Whether the server's lease can be changed, and so has a tab. */
function hasLease(allocation: ComputeAllocation | null): boolean {
  return Boolean(
    allocation?.allowed_actions.some((action) => action === 'policy' || action === 'extend'),
  );
}

/** The server that the address names, or that it named when the page last showed it. */
function useServer(id: string, pool: RunnerPool, inventory: ServerInventory): OneServer | null {
  const before = useRef<OneServer | null>(null);
  const { hosts } = pool;
  const { inventory: read } = inventory;
  const groups = pool.pool === null ? undefined : pool.servers;
  // The same object until something is read, for what is worked out from it.
  const server = useMemo(() => {
    const servers = withPool(read, hosts);
    let found: OneServer | null = null;
    for (const name of namesOf(id, before.current, hosts))
      found ??= findServer(name, servers, groups);
    return found;
  }, [id, read, hosts, groups]);
  useEffect(() => {
    before.current = server ?? before.current;
  });
  return server;
}

export default function ServerPage({ id, tab }: { id: string; tab: ServerTab }) {
  const pool = useRunnerPool();
  const inventory = useServerInventory({ onHostsChanged: () => void pool.load(true) });
  const actions = useHostActions(pool);
  const { acted } = pool;
  const { refresh } = inventory;
  useEffect(() => {
    if (acted > 0) void refresh();
  }, [acted, refresh]);

  const answered =
    (pool.pool !== null || pool.error !== null) &&
    (inventory.catalog !== null || inventory.providersFailed) &&
    (inventory.inventory !== null || inventory.serversFailed);
  const server = useServer(id, pool, inventory);
  // A setup that stopped stands over the facts of its server.
  const drawn = useDrawn(
    answered && (!server?.allocation || inventory.operationsRead !== 'waiting'),
  );
  if (pool.denied || inventory.denied)
    return <AdminRequired message="Your access to the servers was revoked." />;

  // One kept from the last visit may be gone, and one added since is not in the kept answer.
  const missing = server === null && answered && (inventory.current || inventory.serversFailed);
  return (
    <AdminPage section="servers">
      {server && drawn ? (
        <FoundServer
          id={id}
          tab={tab}
          server={server}
          pool={pool}
          inventory={inventory}
          actions={actions}
        />
      ) : (
        <NoServerYet id={id} missing={missing} pool={pool} inventory={inventory} />
      )}
    </AdminPage>
  );
}

const TAB_LABELS: Record<ServerTab, string> = {
  overview: 'Overview',
  settings: 'Settings',
  lease: 'Lease',
  history: 'History',
};

const NO_DEFINITIONS: HostSettingDefinition[] = [];

const BACK = <BackLink href={SERVERS_HREF}>Servers</BackLink>;

/** Why what the page shows may be old, or is not there. */
function Unread({ pool, inventory }: { pool: RunnerPool; inventory: ServerInventory }) {
  return (
    <>
      <ReadNotice error={pool.error} onRetry={() => void pool.load()} />
      {pool.refreshFailed && <StaleReadNote observedAt={pool.pool?.observedAt} />}
      <InventoryUnread inventory={inventory} />
    </>
  );
}

function NoServerYet({
  id,
  missing,
  pool,
  inventory,
}: {
  id: string;
  missing: boolean;
  pool: RunnerPool;
  inventory: ServerInventory;
}) {
  const failed = pool.error !== null || inventory.serversFailed;
  const gone = missing && !failed;
  return (
    <>
      <PageHeader back={BACK} title={gone ? 'Server not found' : 'Server'}>
        {!missing && <DetailLines states={<Bone className="my-1 h-3 w-20" />} />}
      </PageHeader>
      <Unread pool={pool} inventory={inventory} />
      {gone && (
        <EmptyState>
          No server on the list has this address.{' '}
          <Link className={DETAIL_LINK} href={auditHref({ target: id, everyone: true })}>
            Look for it in the audit log
          </Link>
        </EmptyState>
      )}
      <Outlined
        name="admin:server"
        loading={!missing}
        label="Loading server…"
        outline={<ServerOutline />}
      >
        {null}
      </Outlined>
    </>
  );
}

function ServerOutline() {
  return (
    <div className="flex flex-col gap-6">
      <div className="flex h-[45px] items-center gap-x-5 border-b border-border">
        {['w-16', 'w-14', 'w-14'].map((width, index) => (
          <Bone key={index} className={`h-3 ${width}`} />
        ))}
      </div>
      <GroupOutline rows={3} row="h-[41px]" />
      <GroupOutline rows={3} row="h-[41px]" />
    </div>
  );
}

function FoundServer({
  id,
  tab,
  server,
  pool,
  inventory,
  actions,
}: {
  id: string;
  tab: ServerTab;
  server: OneServer;
  pool: RunnerPool;
  inventory: ServerInventory;
  actions: HostActions;
}) {
  const router = useRouter();
  const [dialog, setDialog] = useState<ServerDialog>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const { allocation } = server;
  // What the address names the server by, which its tabs keep.
  const address = [server.name, ...server.hosts].includes(id) ? id : server.id;
  useEffect(() => {
    if (address !== id) window.history.replaceState(null, '', serverHref(address, tab));
  }, [address, id, tab]);
  const { hosts, executionProfile } = pool;
  const nodes = useMemo(
    () => serverNodes(server, hosts, executionProfile),
    [server, hosts, executionProfile],
  );
  // The machine picked here, else the one the address names by a host on it.
  const node =
    nodes.find((item) => item.name === picked) ??
    nodes.find((item) => item.members.some((member) => member.host === id)) ??
    nodes[0];
  const lease = hasLease(allocation);
  const tabs = SERVER_TABS.filter((item) => item !== 'lease' || lease);
  const linkTo = (place: string, item: ServerTab) =>
    `${window.location.origin}${serverHref(place, item)}`;

  /** Shows an operation this page has started, or that was asked for. */
  const follow = (operation: ComputeOperation) => {
    inventory.keepOperation(operation);
    setDialog({ operation: operation.id });
  };
  const nodeBar = nodes.length > 1 && node && (
    <NodeBar
      nodes={nodes}
      node={node}
      onPick={setPicked}
      onRemove={(name) => setDialog({ node: name })}
      pool={pool}
      actions={actions}
    />
  );

  return (
    <ServerValues
      server={server}
      nodes={nodes}
      node={node}
      onNode={setPicked}
      address={address}
      tab={tab}
      pool={pool}
      inventory={inventory}
    >
      <ServerHead
        back={BACK}
        server={server}
        nodes={nodes}
        inventory={inventory}
        pool={pool}
        actions={actions}
        onRelease={() => setDialog('release')}
        onRemove={() => setDialog('remove')}
      />
      <div className="flex flex-col gap-3 empty:hidden">
        <Unread pool={pool} inventory={inventory} />
        <Notice error={pool.notice?.error}>{pool.notice?.text}</Notice>
      </div>
      <TabStrip
        kind="link"
        label="Server sections"
        current={tab}
        items={tabs.map((value) => ({
          value,
          label: TAB_LABELS[value],
          href: serverHref(address, value),
        }))}
      />
      <TabPanel shown={tab === 'overview'}>
        {nodeBar}
        <OverviewTab
          key={node?.name}
          shown={tab === 'overview'}
          server={server}
          node={node}
          pool={pool}
          inventory={inventory}
          onOperation={follow}
          onShowOperation={(operation) => setDialog({ operation })}
        />
      </TabPanel>
      <TabPanel shown={tab === 'settings'}>
        {nodeBar}
        <SettingsTab
          shown={tab === 'settings'}
          server={server}
          node={node}
          // Of several machines, the address by its host leads to this one.
          address={linkTo(nodes.length > 1 && node ? node.host.host : address, 'settings')}
          pool={pool}
          inventory={inventory}
        />
      </TabPanel>
      <TabPanel shown={tab === 'lease'}>
        {allocation && lease ? (
          <LeaseTab
            allocation={allocation}
            inventory={inventory}
            onOperation={follow}
            onShowOperation={(operation) => setDialog({ operation })}
          />
        ) : (
          <EmptyState>This server has no lease.</EmptyState>
        )}
      </TabPanel>
      {tab === 'history' && (
        <HistoryTab
          server={server}
          inventory={inventory}
          definitions={pool.pool?.hostSettingDefinitions ?? NO_DEFINITIONS}
          refreshKey={pool.acted}
          onDenied={pool.deny}
          onShowOperation={(operation) => setDialog({ operation })}
        />
      )}
      <ServerDialogs
        open={dialog}
        onOpen={setDialog}
        server={server}
        nodes={nodes}
        pool={pool}
        inventory={inventory}
        onOperation={follow}
        onHistory={() => {
          setDialog(null);
          router.push(serverHref(address, 'history'));
        }}
        onRemoved={(name) => {
          setDialog(null);
          toast.success(`${name} removed`);
        }}
        onGone={() => router.replace(SERVERS_HREF)}
      />
    </ServerValues>
  );
}

/** What is typed in a tab is kept while another is shown. */
function TabPanel({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <div hidden={!shown} className="flex flex-col gap-6 [&[hidden]]:hidden">
      {children}
    </div>
  );
}
