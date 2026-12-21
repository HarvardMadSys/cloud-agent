// The Audit log's export: every row the filters match, newest first, read a
// page at a time from the same route the list reads, up to a limit, and
// written as CSV or JSON with the sentence the page shows beside each row.

import type {
  AdminAuditLogEntry,
  AdminAuditLogQuery,
  HostSettingDefinition,
} from '@/lib/api/admin';
import { listAdminAuditLog } from '@/lib/api/admin';

import { describeAuditEntry } from './describe';

/** The most rows one export reads: 50 pages of the largest page the server serves. */
export const EXPORT_LIMIT = 5_000;
const PAGE = 100;

export interface CollectedRows {
  entries: AdminAuditLogEntry[];
  /** More rows match than the limit let the export read. */
  truncated: boolean;
}

/** Every row `query` matches, newest first, up to {@link EXPORT_LIMIT}. */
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

/** An export row: what the server returned, and the sentence the page shows for it. */
function exported(entry: AdminAuditLogEntry, definitions: HostSettingDefinition[]) {
  const { id, created_at, action, ...rest } = entry;
  return { id, created_at, action, description: describeAuditEntry(entry, definitions), ...rest };
}

/**
 * One CSV cell. Text that a spreadsheet would run as a formula (starting with
 * `=`, `+`, `-`, `@` or a tab) gets a leading `'`: names and reasons in the
 * trail are typed by users, and opening the export must not run them.
 */
function cell(value: unknown): string {
  if (value === null || value === undefined) return '';
  let text = typeof value === 'object' ? JSON.stringify(value) : String(value);
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

/**
 * The rows as CSV: one column per field the server returns, the sentence
 * after the action, and the details as JSON. A byte-order mark first, so a
 * spreadsheet reads non-English names as UTF-8.
 */
export function auditCsv(
  entries: AdminAuditLogEntry[],
  definitions: HostSettingDefinition[],
): string {
  const rows = entries.map((entry) => exported(entry, definitions));
  const columns = rows.length > 0 ? Object.keys(rows[0]) : ['id', 'created_at', 'action'];
  const lines = [
    columns.join(','),
    ...rows.map((row) => columns.map((column) => cell(row[column as keyof typeof row])).join(',')),
  ];
  return `\uFEFF${lines.join('\r\n')}\r\n`;
}

/** The rows as JSON, with what was asked for and whether the limit cut it short. */
export function auditJson(
  collected: CollectedRows,
  query: AdminAuditLogQuery,
  definitions: HostSettingDefinition[],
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
      entries: collected.entries.map((entry) => exported(entry, definitions)),
    },
    null,
    2,
  )}\n`;
}

/** `audit-log-2026-12-21T1530Z.csv`: when, in UTC, to the minute. */
export function exportFilename(format: 'csv' | 'json', at: Date = new Date()): string {
  const stamp = at.toISOString().slice(0, 16).replace(':', '');
  return `audit-log-${stamp}Z.${format}`;
}
