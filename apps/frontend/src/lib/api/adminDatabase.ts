import { agentApiBase } from '@/config/env';
import { fetchWithAuth, jsonOrThrow } from './client';
import { expectOk } from './request';
import { attachmentFilename } from './agents/workspace';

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
  return jsonOrThrow<DatabaseTools>(
    await fetchWithAuth(agentApiBase, '/admin/agent/database-tools/setup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
      signal,
      cache: 'no-store',
    }),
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
  return jsonOrThrow<DatabaseTools>(
    await fetchWithAuth(agentApiBase, '/admin/agent/database-tools', { signal, cache: 'no-store' }),
  );
}

export async function getDatabaseTables(signal?: AbortSignal): Promise<DatabaseTables> {
  return jsonOrThrow<DatabaseTables>(
    await fetchWithAuth(agentApiBase, '/admin/agent/database/tables', {
      signal,
      cache: 'no-store',
    }),
  );
}

export async function queryDatabase(
  query: DatabaseQuery,
  signal?: AbortSignal,
): Promise<DatabaseQueryResult> {
  return jsonOrThrow<DatabaseQueryResult>(
    await fetchWithAuth(agentApiBase, '/admin/agent/database/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(query),
      signal,
      cache: 'no-store',
    }),
  );
}

/** Whether Settings allow a backup download, and whether the control plane has pg_dump. */
export interface DatabaseBackupStatus {
  enabled: boolean;
  available: boolean;
}

export async function getDatabaseBackupStatus(signal?: AbortSignal): Promise<DatabaseBackupStatus> {
  return jsonOrThrow<DatabaseBackupStatus>(
    await fetchWithAuth(agentApiBase, '/admin/agent/database-backup', {
      signal,
      cache: 'no-store',
    }),
  );
}

/**
 * A full pg_dump of the Agent database, in its custom format.
 *
 * Fetched rather than opened as a link, so a refusal (turned off, or a backup
 * already running) is reported on the page instead of replacing it, and a dump
 * that fails part way rejects instead of saving a cut file.
 */
export async function downloadDatabaseBackup(
  signal?: AbortSignal,
): Promise<{ blob: Blob; filename: string }> {
  const resp = await fetchWithAuth(agentApiBase, '/admin/agent/database-backup', {
    method: 'POST',
    signal,
    cache: 'no-store',
  });
  await expectOk(resp);
  return {
    blob: await resp.blob(),
    filename:
      attachmentFilename(resp.headers.get('Content-Disposition')) ?? 'cloud-agent-database.dump',
  };
}
