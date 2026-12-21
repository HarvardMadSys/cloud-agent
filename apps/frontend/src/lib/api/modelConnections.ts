import { config } from '@/config/env';
import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError, worded } from '@/lib/utils/errors';
import type { ModelEffortOfferApi } from './agents/config';
import { fetchWithAuth, jsonOrThrow } from './client';
import { expectOk, jsonOrThrowKeeping, jsonRequest } from './request';

export type ModelProtocol = 'chat_completions' | 'responses' | 'anthropic_messages';

/**
 * One model's state. `ready`: verified, with the agents in `runtimes`;
 * `failed`: the check could not determine anything (unreachable, key refused,
 * rate limited…); `unsupported`: the provider answered and no API completed a
 * streaming tool call. A saved model is always `ready`; `unverified` is a
 * backstop the server should never answer for one.
 */
type ModelStatusKind = 'ready' | 'unverified' | 'failed' | 'unsupported';

/**
 * What one native API's check found for a model. The settings page shows its
 * category's own sentence for the APIs an agent that cannot use the model needed.
 */
interface ProtocolResult {
  status: string;
  category: string;
  message: string;
  http_status: number | null;
}

/** How one agent reaches a model. Never shown on the settings page. */
interface AgentPath {
  runtime: string;
  mode: 'direct' | 'translated';
  client_protocol: ModelProtocol;
  upstream_protocol: ModelProtocol;
}

/**
 * What the provider's model listing declared about one API's reasoning levels
 * for a model: `supported` with `levels`, `unsupported`, or `unknown` with a
 * `reason` (`not_read`: never read; `listing_unavailable`; `not_listed`;
 * `not_declared`; `conflicting_declarations`: two shapes in one entry disagree).
 */
interface EffortFact {
  status: 'supported' | 'unsupported' | 'unknown';
  levels: string[];
  source?: string;
  reason?: string;
}

export interface ModelStatus {
  model: string;
  status: ModelStatusKind;
  category: string | null;
  message: string;
  /** The agents a task may run this model with: what the server accepts. */
  runtimes: string[];
  paths: AgentPath[];
  protocols: Partial<Record<ModelProtocol, ProtocolResult>>;
  /**
   * Each agent with no path to a verified model, and the APIs whose checks it
   * needed: its own, then the one the helper translates it onto. Optional in the API.
   */
  unavailable?: Record<string, ModelProtocol[]>;
  checked_at: string | null;
  /** Per API. */
  efforts: Partial<Record<ModelProtocol, EffortFact>>;
  /** When the listings were last asked; a level a refresh kept from an earlier read is older. */
  efforts_checked_at: string | null;
  /**
   * Per agent in `runtimes`, the levels a turn may run at besides Auto: what
   * the composer offers it (`model_efforts` in `/config`). Optional in the API.
   */
  agent_efforts?: Record<string, ModelEffortOfferApi>;
}

export interface ModelConnection {
  id: string;
  name: string;
  base_url: string;
  models: string[];
  enabled: boolean;
  has_api_key: boolean;
  /** Every agent at least one listed model can run with. */
  runtimes: string[];
  model_status: ModelStatus[];
  created_at: string;
  updated_at: string;
  /**
   * Turns on it go through the model relay with the deployment's secret: its
   * Base URL is on the sign-in provider's origin while the secret is set.
   * Only such a connection, enabled, is offered the models the provider keeps
   * for this service (`listKeptModels`). Optional in the API.
   */
  relayed?: boolean;
}

/** A connection as a refresh of its reasoning levels left it. */
export interface RefreshedConnection extends ModelConnection {
  /**
   * A model list the provider answered at an earlier read could not be read
   * this time, so what it said then was kept: the levels it declared, or that
   * it declared none or did not list the model. Optional in the API.
   */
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
  /** How many models one owner may verify per hour. */
  checks_per_hour: number;
  /** How many models one connection may list. */
  max_models: number;
  connections: ModelConnection[];
  /**
   * The model provider the owner can create or link an account at for a key
   * of their own; absent when none is offered or a connection already uses it.
   */
  sign_in?: ModelSignInOffer | null;
}

/** A model provider the owner can sign in to, or sign up at, for a key of their own. */
export interface ModelSignInOffer {
  name: string;
  base_url: string;
  /** The provider makes the owner's account itself: one click here, no trip to its page. */
  creates_account?: boolean;
}

/** What a finished sign-in saved, and the configured models it left off. */
export interface ModelSignInResult {
  connection: ModelConnection;
  skipped_models: string[];
}

/**
 * Models the deployment's sign-in provider keeps for this service that one of
 * the owner's connections could add: listed for its key with the service's
 * secret and not without it, and on none of the owner's connections yet.
 */
export interface KeptModelOffer {
  connection_id: string;
  connection_name: string;
  models: string[];
  /** How many more models the connection can list now. */
  room: number;
}

/** A save refused because a model could not be verified: nothing was stored. */
export const VERIFICATION_FAILED = 'model_connection_verification_failed';

/** An added model refused because the connection already lists all it can. */
export const CONNECTION_FULL = 'model_connection_full';

/** A save refused because the owner's hourly checks are used up. */
export const CHECK_LIMIT = 'model_connection_check_limit';

/**
 * A change refused because the connection changed while it was being made
 * (an edit, another tab): nothing was written.
 */
export const CONNECTION_CHANGED = 'model_connection_changed';

/** A save that took longer than verification may. */
export const VERIFICATION_TIMEOUT = 'model_connection_verification_timeout';

/**
 * A refresh that could read neither of the provider's model listings, one of
 * them for a reason that may pass (a timeout, a 5xx, a rate limit, an answer
 * that is not a model list): nothing was written; a later retry may help.
 */
export const LISTING_UNAVAILABLE = 'model_connection_listing_unavailable';

/**
 * A refresh that could read neither listing, each for a reason a retry
 * repeats (no listing at this Base URL, a refusal, a redirect, an answer too
 * large): nothing was written, and trying again will not help.
 */
export const LISTING_UNUSABLE = 'model_connection_listing_unusable';

/** A refresh whose key the provider refused: nothing was written; a new key helps. */
export const KEY_REFUSED = 'model_connection_key_refused';

/** Each verified model's result, from a refused save; `null` for any other failure. */
export function refusedModels(cause: unknown): ModelStatus[] | null {
  if (!(cause instanceof APIError) || cause.code !== VERIFICATION_FAILED) return null;
  const models = cause.details?.models;
  return Array.isArray(models) ? (models as ModelStatus[]) : null;
}

/** The model a refused save named as already listed elsewhere, and where; `null` otherwise. */
export function takenModel(cause: unknown): { model: string; connection: string } | null {
  if (!(cause instanceof APIError)) return null;
  const taken = cause.details?.taken as { model?: unknown; connection?: unknown } | undefined;
  return typeof taken?.model === 'string' && typeof taken.connection === 'string'
    ? { model: taken.model, connection: taken.connection }
    : null;
}

/** The fields a refused request named (`base_url`, `models.0`…); `null` for other failures. */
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

/** What `connectionJson` keeps from a refusal's error; none when it has no error. */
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
 * `jsonOrThrow`, keeping what a refusal adds: each model's result from a
 * refused verification, which fields an invalid request named (never the
 * values), which model a save found already listed elsewhere (`taken`), and
 * what a provided connection that could not be enabled still lacks (the
 * `models` without prices, and whether its `budget`). The shared
 * error parser keeps only the type and the message.
 */
export function connectionJson<T>(resp: Response): Promise<T> {
  return jsonOrThrowKeeping<T, RefusalBody>(resp, refusalDetails);
}

const ROOT = '/v1/agent/model-connections';
function path(id: string, suffix = '') {
  return `${ROOT}/${encodeURIComponent(id)}${suffix}`;
}

export async function listModelConnections(): Promise<ModelConnectionList> {
  return jsonOrThrow(await fetchWithAuth(config.apiBase, ROOT, { cache: 'no-store' }));
}

/** Verify every model, then save; a refusal stores nothing (`refusedModels`). */
export async function createModelConnection(input: ModelConnectionInput): Promise<ModelConnection> {
  return connectionJson(await fetchWithAuth(config.apiBase, ROOT, jsonRequest('POST', input)));
}

/**
 * Save changes. A new key or Base URL, or an added model, is verified first;
 * a refusal leaves the connection as it was (`refusedModels`). A new Base URL
 * needs `api_key` too: the server never sends the saved key to another URL
 * (`model_connection_key_required`).
 */
export async function updateModelConnection(
  id: string,
  changes: Partial<ModelConnectionInput> & { enabled?: boolean },
): Promise<ModelConnection> {
  return connectionJson(
    await fetchWithAuth(config.apiBase, path(id), jsonRequest('PATCH', changes)),
  );
}

/**
 * Read again which reasoning levels the provider declares for this
 * connection's models: one hourly check, no inference, nothing else changes.
 * A listing that cannot be read keeps the levels last read from it, and the
 * answer says so (`kept_previous_efforts`) when that listing was read before;
 * when neither can be read, it is refused with `KEY_REFUSED` if the provider
 * refused the key, with `LISTING_UNUSABLE` if a retry would fail the same way,
 * and with `LISTING_UNAVAILABLE` otherwise.
 */
export async function refreshModelConnectionEfforts(id: string): Promise<RefreshedConnection> {
  return connectionJson(
    await fetchWithAuth(config.apiBase, path(id, '/refresh-efforts'), { method: 'POST' }),
  );
}

/**
 * What the deployment's sign-in provider now keeps for this service that the
 * owner's connections could add. Reading it runs no model, saves nothing and
 * uses no hourly check; the server reads the provider at most once in a while.
 */
export async function listKeptModels(signal?: AbortSignal): Promise<KeptModelOffer[]> {
  const response = await fetchWithAuth(config.apiBase, `${ROOT}/kept-models`, {
    cache: 'no-store',
    signal,
  });
  return (await jsonOrThrow<{ offers: KeptModelOffer[] }>(response)).offers;
}

/**
 * Add one model to a connection, against its list as it is now. The model is
 * verified with the connection's saved key first (one hourly check); a refusal
 * changes nothing (`refusedModels`, `CONNECTION_FULL`, `CHECK_LIMIT`).
 */
export async function addConnectionModel(id: string, model: string): Promise<ModelConnection> {
  return connectionJson(
    await fetchWithAuth(config.apiBase, path(id, '/models'), jsonRequest('POST', { model })),
  );
}

/**
 * Verify one saved model again with the connection's saved key (one hourly
 * check), for a model whose checks could not finish: the provider rate limited
 * them, did not answer in time or failed. An API whose check still cannot
 * finish keeps what it had. A model no agent could use then is refused and
 * changes nothing (`refusedModels`, `CHECK_LIMIT`, `VERIFICATION_TIMEOUT`).
 */
export async function recheckConnectionModel(id: string, model: string): Promise<ModelConnection> {
  return connectionJson(
    await fetchWithAuth(config.apiBase, path(id, '/recheck'), jsonRequest('POST', { model })),
  );
}

export async function deleteModelConnection(id: string): Promise<void> {
  const response = await fetchWithAuth(config.apiBase, path(id), { method: 'DELETE' });
  await expectOk(response);
}

/**
 * Where to list model IDs for the form: the Base URL it shows, with the key
 * just entered or, for an edit whose Base URL is unchanged, the saved
 * connection's key (the server refuses a saved key for any other URL).
 */
export type ModelListRequest =
  | { base_url: string; api_key: string }
  | { base_url: string; connection_id: string };

/**
 * The model IDs the provider lists, as suggestions only: nothing is saved,
 * one hourly check is spent, and a picked ID is verified when the form is.
 */
export async function discoverModels(
  request: ModelListRequest,
  signal?: AbortSignal,
): Promise<string[]> {
  const response = await fetchWithAuth(config.apiBase, `${ROOT}/discover-models`, {
    ...jsonRequest('POST', request),
    cache: 'no-store',
    signal,
  });
  return (await jsonOrThrow<{ models: string[] }>(response)).models;
}

const SIGN_IN = '/v1/agent/model-sign-in';

/**
 * Why the service would not start, finish or set up a sign-in at the model
 * provider, said in the reader's language: each of these codes has one
 * sentence (`application/model_sign_in.py`, `api/model_sign_in.py`). The
 * sign-in's other refusals name the provider or a connection, which only
 * their sentence says, so they keep the service's words.
 */
const SIGN_IN_REFUSALS: Readonly<Record<string, TranslationKey>> = {
  model_sign_in_expired: 'modelSignIn.refused.expired',
  model_sign_in_in_progress: 'modelSignIn.refused.inProgress',
  model_sign_in_rate_limited: 'modelSignIn.refused.rateLimited',
  model_connections_disabled: 'modelSignIn.refused.disabled',
};

/**
 * Where to send the browser to sign in at the deployment's model provider:
 * its page, with a state and a challenge the server bound to this owner.
 */
export async function startModelSignIn(): Promise<string> {
  const response = await fetchWithAuth(config.apiBase, SIGN_IN, {
    method: 'POST',
    cache: 'no-store',
  });
  const started = await jsonOrThrow<{ authorization_url: string }>(response).catch(
    worded(SIGN_IN_REFUSALS),
  );
  return started.authorization_url;
}

/**
 * Where the provider makes the owner's account itself: one request has it do
 * so and saves the verified connection, without leaving this app.
 */
export async function createModelAccount(): Promise<ModelSignInResult> {
  return connectionJson<ModelSignInResult>(
    await fetchWithAuth(config.apiBase, `${SIGN_IN}/account`, {
      method: 'POST',
      cache: 'no-store',
    }),
  ).catch(worded(SIGN_IN_REFUSALS));
}

/**
 * Hand the provider's code and the state back: the server exchanges them for
 * the owner's key and saves the verified connection. Works once per state.
 */
export async function finishModelSignIn(code: string, state: string): Promise<ModelSignInResult> {
  return connectionJson<ModelSignInResult>(
    await fetchWithAuth(config.apiBase, `${SIGN_IN}/finish`, {
      ...jsonRequest('POST', { code, state }),
      cache: 'no-store',
    }),
  ).catch(worded(SIGN_IN_REFUSALS));
}
