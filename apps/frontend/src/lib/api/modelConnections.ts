import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError, worded } from '@/lib/utils/errors';
import { fetchWithAuth } from './client';
import type { ApiSchemas } from './generated';
import { getJson, jsonOrThrowKeeping, jsonRequest, requestJson } from './request';
import type { Sent } from './sent';

export type ModelProtocol = 'chat_completions' | 'responses' | 'anthropic_messages';

type ModelStatusView = ApiSchemas['ModelStatusView'];

/**
 * `failed`: the check could not finish (unreachable, key refused, rate limited). `unsupported`: no
 * API completed a streaming tool call. `runtimes` is what the server accepts, `unavailable` each
 * agent with no path to the model and the APIs whose checks it needed, `efforts_checked_at` when
 * the listings were last asked (a kept level can be older), and `agent_efforts` by agent the levels
 * a turn may run at besides Auto. The schema keys `protocols`, `efforts` and `unavailable` by any
 * string; the server uses only the APIs it checks.
 */
export type ModelStatus = Sent<Omit<ModelStatusView, 'protocols' | 'efforts' | 'unavailable'>> & {
  protocols: Partial<Record<ModelProtocol, Sent<ApiSchemas['ProtocolResultView']>>>;
  efforts: Partial<Record<ModelProtocol, Sent<ApiSchemas['EffortFactView']>>>;
  /** Optional, unlike the schema: without it the agents left out read as unknown. */
  unavailable?: Record<string, ModelProtocol[]>;
};

/**
 * `relayed`: its turns go through the model relay with the deployment's secret; only such a
 * connection is offered kept models.
 */
export type ModelConnection = Sent<Omit<ApiSchemas['ModelConnectionView'], 'model_status'>> & {
  model_status: ModelStatus[];
};

/**
 * `kept_previous_efforts`: a model listing could not be read this time, so what it said earlier
 * was kept.
 */
export type RefreshedConnection = ModelConnection &
  Sent<Pick<ApiSchemas['RefreshedConnectionView'], 'kept_previous_efforts'>>;

export type ModelConnectionInput = ApiSchemas['ModelConnectionCreate'];

/** `sign_in` is null when none is offered or a connection already uses it. */
export type ModelConnectionList = Sent<Omit<ApiSchemas['ModelConnectionList'], 'connections'>> & {
  connections: ModelConnection[];
};

/** `creates_account`: the provider makes the account itself: one click, no trip to its page. */
export type ModelSignInOffer = Sent<ApiSchemas['ModelSignInOffer']>;

export type ModelSignInResult = Sent<Omit<ApiSchemas['ModelSignInSaved'], 'connection'>> & {
  connection: ModelConnection;
};

/**
 * Models the sign-in provider lists for the owner's key only with this service's secret, and that
 * no connection of theirs has yet.
 */
export type KeptModelOffer = Sent<ApiSchemas['KeptModelOfferView']>;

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

export const CONNECTIONS_ROOT = '/v1/agent/model-connections';
export function connectionPath(id: string, suffix = '') {
  return `${CONNECTIONS_ROOT}/${encodeURIComponent(id)}${suffix}`;
}

export async function listModelConnections(): Promise<ModelConnectionList> {
  return getJson(CONNECTIONS_ROOT);
}

/** Runs no model, saves nothing and uses no hourly check. */
export async function listKeptModels(signal?: AbortSignal): Promise<KeptModelOffer[]> {
  return (
    await getJson<Sent<ApiSchemas['KeptModelOffers']>>(`${CONNECTIONS_ROOT}/kept-models`, signal)
  ).offers;
}

/** Verified with the saved key first (one hourly check); a refusal changes nothing. */
export async function addConnectionModel(id: string, model: string): Promise<ModelConnection> {
  return connectionJson(
    await fetchWithAuth(connectionPath(id, '/models'), jsonRequest('POST', { model })),
  );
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
  const started = await requestJson<ApiSchemas['ModelSignInStart']>(SIGN_IN, {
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
