import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError, worded } from '@/lib/utils/errors';
import type { ModelEffortOfferApi } from './agents/config';
import { fetchWithAuth } from './client';
import { fetchWithProgress } from './progressAnswer';
import { getJson, jsonOrThrowKeeping, jsonRequest, requestJson, requestOk } from './request';

export type ModelProtocol = 'chat_completions' | 'responses' | 'anthropic_messages';

/**
 * `failed`: the check could not finish (unreachable, key refused, rate limited). `unsupported`: no
 * API completed a streaming tool call.
 */
type ModelStatusKind = 'ready' | 'unverified' | 'failed' | 'unsupported';

interface ProtocolResult {
  status: string;
  category: string;
}

/**
 * `unknown` comes with a `reason`; `conflicting_declarations` means that two shapes in one entry
 * disagree.
 */
interface EffortFact {
  levels: string[];
}

export interface ModelStatus {
  model: string;
  status: ModelStatusKind;
  category: string | null;
  message: string;
  /** What the server accepts. */
  runtimes: string[];
  paths: unknown[];
  protocols: Partial<Record<ModelProtocol, ProtocolResult>>;
  /** Each agent with no path to the model, and the APIs whose checks it needed. */
  unavailable?: Record<string, ModelProtocol[]>;
  checked_at: string | null;
  efforts: Partial<Record<ModelProtocol, EffortFact>>;
  /** When the listings were last asked; a kept level can be older. */
  efforts_checked_at: string | null;
  /** By agent, the levels a turn may run at besides Auto. */
  agent_efforts?: Record<string, ModelEffortOfferApi>;
}

export interface ModelConnection {
  id: string;
  name: string;
  base_url: string;
  models: string[];
  enabled: boolean;
  has_api_key: boolean;
  model_status: ModelStatus[];
  updated_at: string;
  /**
   * Its turns go through the model relay with the deployment's secret; only such a connection is
   * offered kept models.
   */
  relayed?: boolean;
}

export interface RefreshedConnection extends ModelConnection {
  /** A model listing could not be read this time, so what it said earlier was kept. */
  kept_previous_efforts?: boolean;
}

export interface ModelConnectionInput {
  name: string;
  base_url: string;
  api_key: string;
  models: string[];
}

export interface ModelConnectionList {
  configured: boolean;
  enabled: boolean;
  max_models: number;
  connections: ModelConnection[];
  /** Absent when none is offered or a connection already uses it. */
  sign_in?: ModelSignInOffer | null;
}

export interface ModelSignInOffer {
  name: string;
  /** The provider makes the account itself: one click, no trip to its page. */
  creates_account?: boolean;
}

export interface ModelSignInResult {
  connection: ModelConnection;
  skipped_models: string[];
}

/**
 * Models the sign-in provider lists for the owner's key only with this service's secret, and that
 * no connection of theirs has yet.
 */
export interface KeptModelOffer {
  connection_id: string;
  connection_name: string;
  models: string[];
  room: number;
}

/** A model could not be verified: nothing was stored. */
export const VERIFICATION_FAILED = 'model_connection_verification_failed';

export const CONNECTION_FULL = 'model_connection_full';

/** The owner's hourly checks are used up. */
export const CHECK_LIMIT = 'model_connection_check_limit';

/** It changed while the change was being made: nothing was written. */
export const CONNECTION_CHANGED = 'model_connection_changed';

export const VERIFICATION_TIMEOUT = 'model_connection_verification_timeout';

/** Neither listing could be read, one for a reason that may pass. */
export const LISTING_UNAVAILABLE = 'model_connection_listing_unavailable';

/** Neither listing could be read, and a retry would fail the same way. */
export const LISTING_UNUSABLE = 'model_connection_listing_unusable';

export const KEY_REFUSED = 'model_connection_key_refused';

/** From a refused save; null for any other failure. */
export function refusedModels(cause: unknown): ModelStatus[] | null {
  if (!(cause instanceof APIError) || cause.code !== VERIFICATION_FAILED) return null;
  const models = cause.details?.models;
  return Array.isArray(models) ? (models as ModelStatus[]) : null;
}

/** The model a refused save named as already listed elsewhere, and where. */
export function takenModel(cause: unknown): { model: string; connection: string } | null {
  if (!(cause instanceof APIError)) return null;
  const taken = cause.details?.taken as { model?: unknown; connection?: unknown } | undefined;
  return typeof taken?.model === 'string' && typeof taken.connection === 'string'
    ? { model: taken.model, connection: taken.connection }
    : null;
}

/** The fields a refused request named (`base_url`, `models.0`…); null for other failures. */
export function invalidFields(cause: unknown): string[] | null {
  if (!(cause instanceof APIError)) return null;
  const fields = cause.details?.fields;
  return Array.isArray(fields) ? (fields as string[]) : null;
}

interface ErrorBody {
  models?: unknown;
  fields?: { field?: unknown }[];
  budget?: unknown;
  taken?: { model?: unknown; connection?: unknown };
}

interface RefusalBody {
  error?: ErrorBody;
  detail?: { error?: ErrorBody };
}

function refusalDetails(body: RefusalBody): Record<string, unknown> | undefined {
  const error = body?.error ?? body?.detail?.error;
  if (!error) return undefined;
  const extra: Record<string, unknown> = {};
  if (Array.isArray(error.models)) extra.models = error.models;
  if (Array.isArray(error.fields)) {
    extra.fields = error.fields.map((item) => String(item?.field ?? ''));
  }
  if (typeof error.budget === 'boolean') extra.budget = error.budget;
  if (typeof error.taken?.model === 'string' && typeof error.taken.connection === 'string') {
    extra.taken = { model: error.taken.model, connection: error.taken.connection };
  }
  return extra;
}

/**
 * Keeps what a refusal adds: each model's result, the invalid fields (never their values), where a
 * model is already listed (`taken`), and what a provided connection still lacks to be enabled.
 */
export function connectionJson<T>(resp: Response): Promise<T> {
  return jsonOrThrowKeeping<T, RefusalBody>(resp, refusalDetails);
}

const ROOT = '/v1/agent/model-connections';
function path(id: string, suffix = '') {
  return `${ROOT}/${encodeURIComponent(id)}${suffix}`;
}

export async function listModelConnections(): Promise<ModelConnectionList> {
  return getJson(ROOT);
}

/** `checked` says that the model's check ended, not what it found. */
export type ModelCheckState = 'waiting' | 'checking' | 'checked';

/** How far a save is with each model it verifies. */
export type ModelChecks = Readonly<Record<string, ModelCheckState>>;

const CHECK_STATES: readonly unknown[] = ['waiting', 'checking', 'checked'];

function modelChecks(progress: Record<string, unknown>): ModelChecks {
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
  return save(ROOT, jsonRequest('POST', input), onChecks);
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
  return save(path(id), jsonRequest('PATCH', changes), onChecks);
}

/**
 * Uses one hourly check and runs no inference. Refused with `KEY_REFUSED`, `LISTING_UNUSABLE` or
 * `LISTING_UNAVAILABLE` when neither listing can be read.
 */
export async function refreshModelConnectionEfforts(id: string): Promise<RefreshedConnection> {
  return connectionJson(await fetchWithAuth(path(id, '/refresh-efforts'), { method: 'POST' }));
}

/** Runs no model, saves nothing and uses no hourly check. */
export async function listKeptModels(signal?: AbortSignal): Promise<KeptModelOffer[]> {
  return (await getJson<{ offers: KeptModelOffer[] }>(`${ROOT}/kept-models`, signal)).offers;
}

/** Verified with the saved key first (one hourly check); a refusal changes nothing. */
export async function addConnectionModel(id: string, model: string): Promise<ModelConnection> {
  return connectionJson(await fetchWithAuth(path(id, '/models'), jsonRequest('POST', { model })));
}

/**
 * For a model whose checks could not finish (one hourly check). A model that no agent could use
 * then is refused and changes nothing.
 */
export async function recheckConnectionModel(id: string, model: string): Promise<ModelConnection> {
  return connectionJson(await fetchWithAuth(path(id, '/recheck'), jsonRequest('POST', { model })));
}

export async function deleteModelConnection(id: string): Promise<void> {
  await requestOk(path(id), { method: 'DELETE' });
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
      `${ROOT}/discover-models`,
      jsonRequest('POST', request, signal),
    )
  ).models;
}

const SIGN_IN = '/v1/agent/model-sign-in';

/**
 * The refusals said in the reader's language, by code (`application/model_sign_in.py`). The others
 * name the provider or a connection, so they keep the service's words.
 */
const SIGN_IN_REFUSALS: Readonly<Record<string, TranslationKey>> = {
  model_sign_in_expired: 'modelSignIn.refused.expired',
  model_sign_in_in_progress: 'modelSignIn.refused.inProgress',
  model_sign_in_rate_limited: 'modelSignIn.refused.rateLimited',
  model_connections_disabled: 'modelSignIn.refused.disabled',
};

/** The provider's page, with a state and a challenge the server bound to this owner. */
export async function startModelSignIn(): Promise<string> {
  const started = await requestJson<{ authorization_url: string }>(SIGN_IN, {
    method: 'POST',
  }).catch(worded(SIGN_IN_REFUSALS));
  return started.authorization_url;
}

export async function createModelAccount(): Promise<ModelSignInResult> {
  return connectionJson<ModelSignInResult>(
    await fetchWithAuth(`${SIGN_IN}/account`, { method: 'POST' }),
  ).catch(worded(SIGN_IN_REFUSALS));
}

/** Works once per state. */
export async function finishModelSignIn(code: string, state: string): Promise<ModelSignInResult> {
  return connectionJson<ModelSignInResult>(
    await fetchWithAuth(`${SIGN_IN}/finish`, jsonRequest('POST', { code, state })),
  ).catch(worded(SIGN_IN_REFUSALS));
}
