import { fetchWithAuth } from './client';
import { getJson, jsonRequest, requestJson } from './request';
import { readDownload } from './agents/workspace';

export interface DatabaseTools {
  enabled: boolean;
  available: boolean;
  url: string | null;
  setup_required?: boolean;
  /** The Private pgAdmin URL to save again, when setup was done and the setting cleared. */
  restore_url?: string | null;
}

export async function setupPgAdmin(
  email: string,
  password: string,
  signal?: AbortSignal,
): Promise<DatabaseTools> {
  return requestJson(
    '/admin/agent/database-tools/setup',
    jsonRequest('POST', { email, password }, signal),
  );
}

interface DatabaseColumn {
  name: string;
  data_type: string;
  nullable: boolean;
}

export interface DatabaseTable {
  name: string;
  columns: DatabaseColumn[];
  primary_key: string[];
}

interface DatabaseTables {
  tables: DatabaseTable[];
}

export type DatabaseFilterOperator =
  | 'eq'
  | 'ne'
  | 'contains'
  | 'gt'
  | 'gte'
  | 'lt'
  | 'lte'
  | 'is_null'
  | 'is_not_null';

export interface DatabaseFilter {
  column: string;
  operator: DatabaseFilterOperator;
  value?: string | null;
}

export interface DatabaseQuery {
  table: string;
  filters: DatabaseFilter[];
  order_by?: string | null;
  order_direction: 'asc' | 'desc';
  limit: number;
  offset: number;
}

export interface DatabaseQueryResult {
  table: string;
  columns: string[];
  rows: unknown[][];
  limit: number;
  offset: number;
  has_more: boolean;
  elapsed_ms: number;
  text_limit: number;
}

export async function getDatabaseTools(signal?: AbortSignal): Promise<DatabaseTools> {
  return getJson('/admin/agent/database-tools', signal);
}

export async function getDatabaseTables(signal?: AbortSignal): Promise<DatabaseTables> {
  return getJson('/admin/agent/database/tables', signal);
}

export async function queryDatabase(
  query: DatabaseQuery,
  signal?: AbortSignal,
): Promise<DatabaseQueryResult> {
  return requestJson('/admin/agent/database/query', jsonRequest('POST', query, signal));
}

export interface DatabaseBackupStatus {
  enabled: boolean;
  available: boolean;
}

export async function getDatabaseBackupStatus(signal?: AbortSignal): Promise<DatabaseBackupStatus> {
  return getJson('/admin/agent/database-backup', signal);
}

/**
 * Fetched rather than opened as a link, so that a refusal is reported on the page and a dump that
 * fails part way rejects instead of saving a cut file.
 */
export async function downloadDatabaseBackup(
  signal?: AbortSignal,
): Promise<{ blob: Blob; filename: string }> {
  const resp = await fetchWithAuth('/admin/agent/database-backup', {
    method: 'POST',
    signal,
    cache: 'no-store',
  });
  return readDownload(resp, 'cloud-agent-database.dump');
}
