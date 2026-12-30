import { fetchWithAuth } from './client';
import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson } from './request';
import { readDownload } from './agents/workspace';

export type DatabaseTools = ApiSchemas['DatabaseTools'];

export async function setupPgAdmin(
  email: string,
  password: string,
  signal?: AbortSignal,
): Promise<DatabaseTools> {
  return requestJson(
    '/v1/admin/database-tools/setup',
    jsonRequest('POST', { email, password }, signal),
  );
}

export type DatabaseTable = ApiSchemas['DatabaseTable'];

export type DatabaseFilter = ApiSchemas['DatabaseFilter'];

export type DatabaseFilterOperator = DatabaseFilter['operator'];

export type DatabaseQuery = ApiSchemas['DatabaseQuery'];

export type DatabaseQueryResult = ApiSchemas['DatabaseQueryResult'];

export async function getDatabaseTools(signal?: AbortSignal): Promise<DatabaseTools> {
  return getJson('/v1/admin/database-tools', signal);
}

export async function getDatabaseTables(
  signal?: AbortSignal,
): Promise<ApiSchemas['DatabaseTables']> {
  return getJson('/v1/admin/database/tables', signal);
}

export async function queryDatabase(
  query: DatabaseQuery,
  signal?: AbortSignal,
): Promise<DatabaseQueryResult> {
  return requestJson('/v1/admin/database/query', jsonRequest('POST', query, signal));
}

export type DatabaseBackupStatus = ApiSchemas['DatabaseBackupStatus'];

export async function getDatabaseBackupStatus(signal?: AbortSignal): Promise<DatabaseBackupStatus> {
  return getJson('/v1/admin/database-backup', signal);
}

/**
 * Fetched rather than opened as a link, so that a refusal is reported on the page and a dump that
 * fails part way rejects instead of saving a cut file.
 */
export async function downloadDatabaseBackup(
  signal?: AbortSignal,
): Promise<{ blob: Blob; filename: string }> {
  const resp = await fetchWithAuth('/v1/admin/database-backup', {
    method: 'POST',
    signal,
    cache: 'no-store',
  });
  return readDownload(resp, 'cloud-agent-database.dump');
}
