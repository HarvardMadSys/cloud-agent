import type { ProvidedModelNoteApi } from './agents/config';
import { fetchWithAuth } from './client';
import type { ApiSchemas } from './generated';
import { connectionJson, type ModelStatus } from './modelConnections';
import { getJson, jsonRequest, requestOk, withQuery } from './request';
import type { Sent } from './sent';

// Money is in millionths of a US dollar, and prices are per million tokens; see `@/lib/money`.

const ROOT = '/admin/agent/operator-model-connections';

export const OPERATOR_MAX_NAME_CHARS = 64;

export const OPERATOR_MAX_DESCRIPTION_CHARS = 60;

export type OperatorModelPrices = Sent<ApiSchemas['OperatorModelPrices']>;

/** The schema leaves a model's status untyped. */
export type OperatorModelConnection = Omit<
  Sent<ApiSchemas['OperatorModelConnectionView']>,
  'model_status'
> & {
  model_status: ModelStatus[];
};

export type OperatorModelConnectionList = Omit<
  Sent<ApiSchemas['OperatorModelConnectionList']>,
  'connections'
> & {
  connections: OperatorModelConnection[];
};

export type OperatorModelConnectionCreate = ApiSchemas['OperatorModelConnectionCreate'];

/** A field left out is kept. */
export type OperatorModelConnectionUpdate = ApiSchemas['OperatorModelConnectionUpdate'];

export type OperatorModelUsageRow = Sent<ApiSchemas['OperatorModelUsageRow']>;

export type OperatorModelUsage = Sent<ApiSchemas['OperatorModelUsageResponse']>;

function path(id: string, suffix = '') {
  return `${ROOT}/${encodeURIComponent(id)}${suffix}`;
}

export async function listOperatorModelConnections(
  signal?: AbortSignal,
): Promise<OperatorModelConnectionList> {
  return getJson(ROOT, signal);
}

/** Verifies the models first, which can take minutes; a refusal stores nothing. */
export async function createOperatorModelConnection(
  input: OperatorModelConnectionCreate,
): Promise<OperatorModelConnection> {
  return connectionJson(await fetchWithAuth(ROOT, jsonRequest('POST', input)));
}

/** A new key or Base URL is verified first; a refusal changes nothing. */
export async function updateOperatorModelConnection(
  id: string,
  changes: OperatorModelConnectionUpdate,
): Promise<OperatorModelConnection> {
  return connectionJson(await fetchWithAuth(path(id), jsonRequest('PATCH', changes)));
}

/** Reads the provider's models and prices again, dropping what it no longer lists. */
export async function refreshOperatorModels(id: string): Promise<OperatorModelConnection> {
  return connectionJson(await fetchWithAuth(path(id, '/refresh-models'), { method: 'POST' }));
}

/** Replaces every model's note at once. */
export async function setOperatorModelNotes(
  id: string,
  notes: Record<string, ProvidedModelNoteApi>,
): Promise<OperatorModelConnection> {
  return connectionJson(
    await fetchWithAuth(path(id, '/model-notes'), jsonRequest('PUT', { notes })),
  );
}

export async function deleteOperatorModelConnection(id: string): Promise<void> {
  await requestOk(path(id), { method: 'DELETE' });
}

/** By UTC day (`YYYY-MM-DD`), at the prices listed at the time. */
export async function getOperatorModelUsage(
  id: string,
  range: { from: string; to: string },
  signal?: AbortSignal,
): Promise<OperatorModelUsage> {
  return getJson(withQuery(path(id, '/usage'), range), signal);
}
