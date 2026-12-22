import type { ProvidedModelNoteApi } from './agents/config';
import { fetchWithAuth } from './client';
import { connectionJson, type ModelStatus } from './modelConnections';
import { getJson, jsonRequest, requestOk, withQuery } from './request';

// Money is in millionths of a US dollar, and prices are per million tokens; see `@/lib/money`.

const ROOT = '/admin/agent/operator-model-connections';

export const OPERATOR_MAX_NAME_CHARS = 64;

export const OPERATOR_MAX_DESCRIPTION_CHARS = 60;

export interface OperatorModelPrices {
  input_price: number;
  output_price: number;
  /** Null records them at `input_price`. */
  cache_read_price: number | null;
  /** Null records them at `input_price`. */
  cache_write_price: number | null;
}

export interface OperatorModelConnection {
  id: string;
  name: string;
  base_url: string;
  models: string[];
  enabled: boolean;
  /** A model listed with no prices is absent: its use is recorded by tokens alone. */
  prices: Record<string, OperatorModelPrices>;
  model_status: ModelStatus[];
  model_notes?: Record<string, ProvidedModelNoteApi>;
  /** Since when the provider has refused the stored key; null is healthy. */
  key_refused_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface OperatorModelConnectionList {
  connections: OperatorModelConnection[];
  /** Enrolled servers that reach the model relay; zero means that no turn can run on one. */
  relay_hosts: number;
  feature_enabled: boolean;
}

export interface OperatorModelConnectionCreate {
  name: string;
  base_url: string;
  api_key: string;
}

/** A field left out is kept. */
export interface OperatorModelConnectionUpdate {
  name?: string;
  base_url?: string;
  api_key?: string;
  enabled?: boolean;
}

export interface OperatorModelUsageRow {
  day: string;
  account_id: string;
  email: string;
  model: string;
  requests: number;
  cost_microusd: number;
  /** Cached ones included. */
  input_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  output_tokens: number;
  /** Of `requests`: the provider's answer named no usage or was cut short. */
  estimated_requests: number;
}

export interface OperatorModelUsage {
  rows: OperatorModelUsageRow[];
  truncated: boolean;
}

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
): Promise<OperatorModelUsage> {
  return getJson(withQuery(path(id, '/usage'), range));
}
