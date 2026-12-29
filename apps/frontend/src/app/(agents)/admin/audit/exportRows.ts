import type {
  AdminAuditLogEntry,
  AdminAuditLogQuery,
  HostSettingDefinition,
} from '@/lib/api/admin';
import { listAdminAuditLog } from '@/lib/api/admin';

import { csvCell } from '../csv';
import { describeAuditEntry, type ServerNames } from './describe';

/** 50 pages of the largest page the server serves. */
export const EXPORT_LIMIT = 5_000;
const PAGE = 100;

export interface CollectedRows {
  entries: AdminAuditLogEntry[];
  truncated: boolean;
}

export async function collectAuditRows(
  query: AdminAuditLogQuery,
  signal: AbortSignal,
  onProgress: (read: number) => void = () => undefined,
): Promise<CollectedRows> {
  const entries: AdminAuditLogEntry[] = [];
  let before: number | null = null;
  for (;;) {
    const page = await listAdminAuditLog({ ...query, before, limit: PAGE }, signal);
    entries.push(...page.entries);
    if (page.next_before === null) return { entries, truncated: false };
    if (entries.length >= EXPORT_LIMIT) {
      return { entries: entries.slice(0, EXPORT_LIMIT), truncated: true };
    }
    before = page.next_before;
    onProgress(entries.length);
  }
}

/** The sentence names a server as the page does; its id is in `target_id` and `details`. */
function exported(
  entry: AdminAuditLogEntry,
  definitions: HostSettingDefinition[],
  servers: ServerNames,
) {
  const { id, created_at, action, ...rest } = entry;
  const description = describeAuditEntry(entry, definitions, servers);
  return { id, created_at, action, description, ...rest };
}

/** A byte-order mark first, so a spreadsheet reads non-English names as UTF-8. */
export function auditCsv(
  entries: AdminAuditLogEntry[],
  definitions: HostSettingDefinition[],
  servers: ServerNames,
): string {
  const rows = entries.map((entry) => exported(entry, definitions, servers));
  const columns = rows.length > 0 ? Object.keys(rows[0]) : ['id', 'created_at', 'action'];
  const lines = [
    columns.join(','),
    ...rows.map((row) =>
      columns.map((column) => csvCell(row[column as keyof typeof row])).join(','),
    ),
  ];
  return `\uFEFF${lines.join('\r\n')}\r\n`;
}

export function auditJson(
  collected: CollectedRows,
  query: AdminAuditLogQuery,
  definitions: HostSettingDefinition[],
  servers: ServerNames,
  exportedAt: Date = new Date(),
): string {
  const filters = Object.fromEntries(
    Object.entries(query).filter(([, value]) => value !== null && value !== undefined),
  );
  return `${JSON.stringify(
    {
      exported_at: exportedAt.toISOString(),
      filters,
      limit: EXPORT_LIMIT,
      truncated: collected.truncated,
      count: collected.entries.length,
      entries: collected.entries.map((entry) => exported(entry, definitions, servers)),
    },
    null,
    2,
  )}\n`;
}

/** `audit-log-2026-12-21T1530Z.csv`, in UTC. */
export function exportFilename(format: 'csv' | 'json', at: Date = new Date()): string {
  const stamp = at.toISOString().slice(0, 16).replace(':', '');
  return `audit-log-${stamp}Z.${format}`;
}
