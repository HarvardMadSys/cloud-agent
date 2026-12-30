'use client';

import { useMemo, useState } from 'react';

import { ListTable } from '@/components/features/admin/list/ListTable';
import { LIST_AREA } from '@/components/features/admin/list/listFolds';
import { useAuth } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Section } from '@/components/ui/Section';
import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import { serverNames, serversIn } from '@/lib/api/serverNames';

import { useAdminView } from '../../adminKept';
import { auditColumns } from '../../audit/auditColumns';
import { AuditDrawer } from '../../audit/AuditDrawer';
import { recordNames, type RecordNames } from '../../audit/recordNames';
import { DETAIL_COLUMN } from '../../console';
import { LoadMore } from '../../CursorList';
import { ServerActivity } from '../../hosts/ServerOperations';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { ReadNotice } from '../../ReadNotice';
import {
  serverHistory,
  type HistoryTarget,
  type ServerHistoryPage,
} from '../../reads/serverHistory';
import { useCursorPages, type CursorPages } from '../../useCursorPages';
import type { OneServer } from './oneServer';

const UNREAD = { names: recordNames(new Map(), []), servers: new Map<string, string>() };

const merge = (previous: ServerHistoryPage, next: ServerHistoryPage): ServerHistoryPage => ({
  ...next,
  entries: [...previous.entries, ...next.entries],
});

function targetsOf({ allocation, hosts }: OneServer): HistoryTarget[] {
  return [
    ...(allocation ? [{ type: 'compute_server', id: allocation.id }] : []),
    ...hosts.map((id) => ({ type: 'host', id })),
  ];
}

export function HistoryTab({
  server,
  inventory,
  definitions,
  refreshKey,
  onDenied,
  onShowOperation,
}: {
  server: OneServer;
  inventory: ServerInventory;
  definitions: HostSettingDefinition[];
  /** Changes with each action on the server. */
  refreshKey: number;
  /** Memoize it. */
  onDenied: () => void;
  onShowOperation: (id: string) => void;
}) {
  const account = useSignedInAccount();
  const snapshot = inventory.inventory;
  const known = useMemo(
    () =>
      snapshot
        ? { names: recordNames(serverNames(snapshot), []), servers: serversIn(snapshot) }
        : UNREAD,
    [snapshot],
  );
  const targets = targetsOf(server);
  const list = useCursorPages<ServerHistoryPage>({
    first: useAdminView(serverHistory, targets, null),
    refreshKey,
    next: (before) => serverHistory.read(account, targets, Number(before)),
    merge,
    onDenied,
  });
  return (
    <div className={DETAIL_COLUMN}>
      {server.allocation && (
        <Section title="Operations">
          <ServerActivity
            allocation={server.allocation}
            operations={inventory.visibleOperations}
            read={inventory.operationsRead}
            onOpen={onShowOperation}
          />
        </Section>
      )}
      <Section title="Changes">
        <Changes list={list} definitions={definitions} {...known} />
      </Section>
    </div>
  );
}

const entryKey = (entry: AdminAuditLogEntry) => String(entry.id);

/** What the audit log has of the server and its hosts, in the Audit log's columns and drawer. */
function Changes({
  list,
  definitions,
  names,
  servers,
}: {
  list: CursorPages<ServerHistoryPage>;
  definitions: HostSettingDefinition[];
  names: RecordNames;
  servers: ReadonlyMap<string, string>;
}) {
  const userId = useAuth().state.user?.id ?? null;
  const [open, setOpen] = useState<AdminAuditLogEntry | null>(null);
  const columns = useMemo(
    () => auditColumns({ definitions, names, userId, onOpen: setOpen }),
    [definitions, names, userId],
  );
  const { page } = list;
  const entries = page?.entries ?? null;
  const listed = open && entries?.find(({ id }) => id === open.id);
  return (
    <>
      {page && (
        <ReadNotice error={list.error} stale={list.stale} what="changes" onRetry={list.retry} />
      )}
      <div className={LIST_AREA}>
        <ListTable
          name="admin:server-history"
          label="Changes to this server"
          what="changes"
          columns={columns}
          rows={entries}
          rowKey={entryKey}
          open={open && entryKey(open)}
          onWalk={(key) => {
            const next = entries?.find((entry) => entryKey(entry) === key);
            if (next) setOpen(next);
          }}
          loading={list.loading}
          error={list.error}
          onRetry={list.retry}
          empty={<p>Nothing recorded for this server yet.</p>}
          more={<LoadMore list={list} what="changes" className="pt-3" />}
        />
      </div>
      {open && (
        <AuditDrawer
          id={open.id}
          // A new read has the later state of a request that was still in progress.
          entry={listed ?? open}
          definitions={definitions}
          names={names}
          servers={servers}
          onClose={() => setOpen(null)}
        />
      )}
    </>
  );
}
