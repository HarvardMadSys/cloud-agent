import type { ModelListRequest } from '@/lib/api/modelConnectionEdits';
import type { ModelConnection, ModelConnectionInput } from '@/lib/api/modelConnections';

export interface ConnectionFields {
  name: string;
  base_url: string;
  models: string[];
  key: string;
}

/** As the server accepts it (`cloud_agent_shared.model_connections.MODEL_ID`). */
const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}$/;

export function isModelId(text: string): boolean {
  return MODEL_ID.test(text.trim());
}

/** A field the owner can fix, as the form and the server name it. */
export type ConnectionField = 'name' | 'base_url' | 'api_key' | 'models';

/** A Base URL the server accepts: HTTPS on 443, with no credentials, query or fragment. */
export function validBaseUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return (
      url.protocol === 'https:' &&
      !/[^\x21-\x7e]/.test(value) &&
      !url.username &&
      !url.password &&
      !url.search &&
      !url.hash &&
      (!url.port || url.port === '443')
    );
  } catch {
    return false;
  }
}

function validKey(value: string): boolean {
  return Boolean(value) && !/[^\x21-\x7e]/.test(value);
}

/** What is wrong with each field before anything is sent. */
export function fieldProblems(fields: ConnectionFields): Partial<Record<ConnectionField, true>> {
  const problems: Partial<Record<ConnectionField, true>> = {};
  if (!fields.name || fields.name.length > 64) problems.name = true;
  if (!validBaseUrl(fields.base_url)) problems.base_url = true;
  if (/[^\x21-\x7e]/.test(fields.key)) problems.api_key = true;
  if (!fields.models.length || fields.models.some((model) => !isModelId(model)))
    problems.models = true;
  return problems;
}

/** `models` with `model` appended once. */
export function withModel(models: readonly string[], model: string): string[] {
  const clean = model.trim();
  return !clean || models.includes(clean) ? [...models] : [...models, clean];
}

function sameList(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((value, index) => value === b[index]);
}

/**
 * A typed Base URL as the server saves it (`clean_base_url`). One the server refuses is kept as
 * typed, less its trailing slashes.
 */
function savedBaseUrl(typed: string): string {
  const parts = /^https:\/\/([^/?#@:]+)(?::(\d*))?(\/[^?#]*)?$/i.exec(typed);
  if (!parts || (parts[2] && Number(parts[2]) !== 443)) return typed.replace(/\/+$/, '');
  return `https://${parts[1].toLowerCase()}${(parts[3] ?? '').replace(/\/+$/, '')}`;
}

export function sameBaseUrl(typed: string, stored: string): boolean {
  return savedBaseUrl(typed) === stored;
}

/**
 * Whether saving needs a typed key: for a new connection or a changed Base URL, or where the one
 * typed was dropped (`rebased`). The saved key is only ever used at the URL it was saved with.
 */
export function keyRequired(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
  dropped = false,
): boolean {
  return dropped || !connection || !sameBaseUrl(fields.base_url, connection.base_url);
}

/**
 * Only what the owner changed, so a rename keeps the key, running agent processes and
 * verification. A blank key keeps the stored one.
 */
export function connectionChanges(
  connection: ModelConnection,
  fields: ConnectionFields,
): Partial<ModelConnectionInput> {
  const changes: Partial<ModelConnectionInput> = {};
  if (fields.name !== connection.name) changes.name = fields.name;
  if (!sameBaseUrl(fields.base_url, connection.base_url)) changes.base_url = fields.base_url;
  if (!sameList(fields.models, connection.models)) changes.models = fields.models;
  if (fields.key) changes.api_key = fields.key;
  return changes;
}

/**
 * The fields of an edit begun at `from`, on the newer `to`: what the owner left alone follows it,
 * and models added or removed on either side stay so. A key typed for a Base URL that is no longer
 * the one shown is dropped, so it never goes to an address it was not typed for.
 */
export function rebased(
  fields: ConnectionFields,
  from: ModelConnection,
  to: ModelConnection,
): ConnectionFields {
  const moved = sameBaseUrl(fields.base_url, from.base_url) && to.base_url !== from.base_url;
  const removed = from.models.filter((model) => !fields.models.includes(model));
  const added = fields.models.filter((model) => !from.models.includes(model));
  return {
    name: fields.name === from.name ? to.name : fields.name,
    base_url: moved ? to.base_url : fields.base_url,
    models: added.reduce(
      withModel,
      to.models.filter((model) => !removed.includes(model)),
    ),
    key: moved ? '' : fields.key,
  };
}

/** Whether every model is verified: for a new connection, key or Base URL. */
function verifiesAll(connection: ModelConnection | undefined, fields: ConnectionFields): boolean {
  if (!connection) return true;
  const changes = connectionChanges(connection, fields);
  return changes.base_url !== undefined || changes.api_key !== undefined;
}

/** The models that saving verifies: all of them, or those added. */
export function modelsToVerify(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
): string[] {
  if (!connection || verifiesAll(connection, fields)) return fields.models;
  return fields.models.filter((model) => !connection.models.includes(model));
}

/** Whether saving calls the provider. */
export function needsVerification(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
): boolean {
  return verifiesAll(connection, fields) || modelsToVerify(connection, fields).length > 0;
}

export function newConnection(fields: ConnectionFields): ModelConnectionInput {
  return {
    name: fields.name,
    base_url: fields.base_url,
    api_key: fields.key,
    models: fields.models,
  };
}

/**
 * What the form can list model IDs with now, or what it still needs: `newKey` for an edit at a
 * changed Base URL, since the saved key is only used at its own URL.
 */
type ModelListSource = { request: ModelListRequest } | { missing: 'details' | 'url' | 'newKey' };

export function modelListSource(
  connection: ModelConnection | undefined,
  fields: ConnectionFields,
): ModelListSource {
  if (!validBaseUrl(fields.base_url)) return { missing: fields.base_url ? 'url' : 'details' };
  if (fields.key) {
    return validKey(fields.key)
      ? { request: { base_url: fields.base_url, api_key: fields.key } }
      : { missing: 'details' };
  }
  if (!connection) return { missing: 'details' };
  if (!sameBaseUrl(fields.base_url, connection.base_url)) return { missing: 'newKey' };
  return { request: { base_url: fields.base_url, connection_id: connection.id } };
}
