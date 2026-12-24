// What Settings alone does with a model connection. A page that starts or shows a task loads
// `modelConnections.ts` before anything else, so this is kept out of it.

import { fetchWithAuth } from './client';
import {
  connectionJson,
  connectionPath,
  CONNECTIONS_ROOT,
  type ModelConnection,
  type ModelConnectionInput,
  type RefreshedConnection,
} from './modelConnections';
import { fetchWithProgress } from './progressAnswer';
import { jsonRequest, requestJson, requestOk } from './request';

/** `checked` says that the model's check ended, not what it found. */
export type ModelCheckState = 'waiting' | 'checking' | 'checked';

/** How far a save is with each model it verifies. */
export type ModelChecks = Readonly<Record<string, ModelCheckState>>;

const CHECK_STATES: readonly unknown[] = ['waiting', 'checking', 'checked'];

export function modelChecks(progress: Record<string, unknown>): ModelChecks {
  const models = Array.isArray(progress.models) ? progress.models : [];
  return Object.fromEntries(
    models
      .filter((item) => typeof item?.model === 'string' && CHECK_STATES.includes(item.state))
      .map((item) => [item.model, item.state]),
  );
}

/** Saves, telling `onChecks`, when given, the state of each model being verified. */
async function save(
  to: string,
  init: RequestInit,
  onChecks?: (checks: ModelChecks) => void,
): Promise<ModelConnection> {
  if (!onChecks) return connectionJson(await fetchWithAuth(to, init));
  return connectionJson(
    await fetchWithProgress(to, init, (progress) => onChecks(modelChecks(progress))),
  );
}

/** Verifies every model first; a refusal stores nothing. */
export async function createModelConnection(
  input: ModelConnectionInput,
  onChecks?: (checks: ModelChecks) => void,
): Promise<ModelConnection> {
  return save(CONNECTIONS_ROOT, jsonRequest('POST', input), onChecks);
}

/**
 * A new key, Base URL or model is verified first; a refusal changes nothing. A new Base URL needs
 * `api_key` too: the server never sends the saved key to another URL.
 */
export async function updateModelConnection(
  id: string,
  changes: Partial<ModelConnectionInput> & { enabled?: boolean },
  onChecks?: (checks: ModelChecks) => void,
): Promise<ModelConnection> {
  return save(connectionPath(id), jsonRequest('PATCH', changes), onChecks);
}

/**
 * Uses one hourly check and runs no inference. Refused with `KEY_REFUSED`, `LISTING_UNUSABLE` or
 * `LISTING_UNAVAILABLE` when neither listing can be read.
 */
export async function refreshModelConnectionEfforts(id: string): Promise<RefreshedConnection> {
  return connectionJson(
    await fetchWithAuth(connectionPath(id, '/refresh-efforts'), { method: 'POST' }),
  );
}

/**
 * For a model whose checks could not finish (one hourly check). A model that no agent could use
 * then is refused and changes nothing.
 */
export async function recheckConnectionModel(id: string, model: string): Promise<ModelConnection> {
  return connectionJson(
    await fetchWithAuth(connectionPath(id, '/recheck'), jsonRequest('POST', { model })),
  );
}

export async function deleteModelConnection(id: string): Promise<void> {
  await requestOk(connectionPath(id), { method: 'DELETE' });
}

/**
 * The key just entered or, while the Base URL is unchanged, the saved connection's: the server
 * refuses a saved key for any other URL.
 */
export type ModelListRequest =
  | { base_url: string; api_key: string }
  | { base_url: string; connection_id: string };

/** Suggestions only: nothing is saved, and one hourly check is spent. */
export async function discoverModels(
  request: ModelListRequest,
  signal?: AbortSignal,
): Promise<string[]> {
  return (
    await requestJson<{ models: string[] }>(
      `${CONNECTIONS_ROOT}/discover-models`,
      jsonRequest('POST', request, signal),
    )
  ).models;
}
