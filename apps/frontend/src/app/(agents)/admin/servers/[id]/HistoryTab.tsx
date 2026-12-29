'use client';

import { useState } from 'react';

import { useAuth } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { DATA_TABLE, DATA_TD, DATA_TD_BUTTON, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import { StatusText } from '@/components/ui/StatusText';
import { TableDetailRow } from '@/components/ui/TableDetailRow';
import { TableScroll } from '@/components/ui/TableScroll';
import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';

import { useAdminView } from '../../adminKept';
import { AuditActor } from '../../audit/AuditActor';
import { AuditRowDetails } from '../../audit/AuditRowDetails';
import { auditOutcome, describeAuditEntry } from '../../audit/describe';
import { DETAIL_COLUMN } from '../../console';
import { CursorList } from '../../CursorList';
import { ServerActivity } from '../../hosts/ServerOperations';
import type { ServerInventory } from '../../hosts/useServerInventory';
import {
  serverHistory,
  type HistoryTarget,
  type ServerHistoryPage,
} from '../../reads/serverHistory';
import { ago, Time } from '../../shared';
import { useCursorPages } from '../../useCursorPages';
import type { OneServer } from './oneServer';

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
  const targets = targetsOf(server);
  const list = useCursorPages<ServerHistoryPage>({
    first: useAdminView(serverHistory, targets, null),
    refreshKey,
    next: (before) => serverHistory.read(account, targets, Number(before)),
    merge,
    onDenied,
  });
  const entries = list.page?.entries ?? [];
  return (
    <div className={DETAIL_COLUMN}>
      {server.allocation && (
        <Section title="Operations">
          <ServerActivity
            allocationId={server.allocation.id}
            operations={inventory.visibleOperations}
            read={inventory.operationsRead}
            onOpen={onShowOperation}
          />
        </Section>
      )}
      <Section title="Changes" ruled={false} className="flex flex-col gap-2">
        <CursorList
          list={list}
          what="changes"
          count={entries.length}
          empty={<EmptyState>Nothing recorded for this server yet.</EmptyState>}
        >
          <Changes entries={entries} definitions={definitions} />
        </CursorList>
      </Section>
    </div>
  );
}

function Changes({
  entries,
  definitions,
}: {
  entries: AdminAuditLogEntry[];
  definitions: HostSettingDefinition[];
}) {
  const userId = useAuth().state.user?.id ?? null;
  const [open, setOpen] = useState<number | null>(null);
  return (
    // `container` lets an open row's details size to the visible width (100cqw).
    <TableScroll label="Changes to this server" container>
      <table className={`${DATA_TABLE} min-w-[560px]`}>
        <thead>
          <tr>
            <th scope="col" className={DATA_TH}>
              What
            </th>
            <th scope="col" className={`${DATA_TH} w-[28%]`}>
              By
            </th>
            <th scope="col" className={`${DATA_TH} w-[16%] ${NUMERIC}`}>
              When
            </th>
          </tr>
        </thead>
        {entries.map((entry) => (
          <Change
            key={entry.id}
            entry={entry}
            userId={userId}
            definitions={definitions}
            open={open === entry.id}
            onToggle={() => setOpen(open === entry.id ? null : entry.id)}
          />
        ))}
      </table>
    </TableScroll>
  );
}

const NOT_DONE: Partial<Record<ReturnType<typeof auditOutcome>, string>> = {
  refused: 'Refused',
  failed: 'Failed',
};

function Change({
  entry,
  userId,
  definitions,
  open,
  onToggle,
}: {
  entry: AdminAuditLogEntry;
  userId: string | null;
  definitions: HostSettingDefinition[];
  open: boolean;
  onToggle: () => void;
}) {
  const unlined = open ? 'border-b-0' : '';
  const notDone = NOT_DONE[auditOutcome(entry)];
  return (
    <tbody className="[&:last-child>tr:last-child>*]:border-b-0">
      <tr className="transition-colors hover:bg-surface-muted/50">
        <th scope="row" className={`${DATA_TD_BUTTON} ${unlined} text-left font-normal`}>
          <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            className="ui-focus-ring flex min-h-11 w-full flex-wrap items-center gap-x-3 rounded-sm py-2.5 text-left text-sm leading-5 text-foreground"
          >
            <span className="min-w-0">{describeAuditEntry(entry, definitions)}</span>
            {notDone && <StatusText tone="error">{notDone}</StatusText>}
          </button>
        </th>
        <td className={`${DATA_TD} ${unlined}`}>
          <AuditActor actor={entry} currentUserId={userId} lines className="text-sm text-muted" />
        </td>
        <td className={`${DATA_TD} ${unlined} ${NUMERIC} whitespace-nowrap text-muted`}>
          <Time value={entry.created_at}>{ago(entry.created_at)}</Time>
        </td>
      </tr>
      <TableDetailRow open={open} columns={3} className="border-b border-border/60 p-0">
        {() => (
          <div className="sticky left-0 z-10 max-w-[100cqw]">
            <AuditRowDetails entry={entry} definitions={definitions} />
          </div>
        )}
      </TableDetailRow>
    </tbody>
  );
}
