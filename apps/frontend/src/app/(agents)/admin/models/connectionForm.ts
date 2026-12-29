import { sameBaseUrl, validBaseUrl } from '@/components/features/settings/modelConnectionChanges';
import {
  OPERATOR_MAX_NAME_CHARS,
  type OperatorModelConnection,
  type OperatorModelConnectionCreate,
  type OperatorModelConnectionUpdate,
  type OperatorModelPrices,
  type OperatorModelUsage,
} from '@/lib/api/adminOperatorModels';
import type { ProvidedModelNoteApi } from '@/lib/api/agents/config';
import { invalidFields, refusedModels, takenModel } from '@/lib/api/modelConnections';
import { say, type Message, type Translator } from '@/lib/i18n/translate';
import { formatUsd } from '@/lib/money';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

export interface ProvidedFields {
  name: string;
  base_url: string;
  /** Write-only; blank keeps the saved key on an edit that keeps the Base URL. */
  key: string;
}

/** As the form and the server name it. */
export type ProvidedField = 'name' | 'base_url' | 'api_key';

const PROVIDED_FIELDS: readonly ProvidedField[] = ['name', 'base_url', 'api_key'];

export function initialFields(connection?: OperatorModelConnection): ProvidedFields {
  return { name: connection?.name ?? '', base_url: connection?.base_url ?? '', key: '' };
}

/**
 * A new connection needs the key, and so does an edit that moves one to another Base URL: the
 * server sends the saved key only to the Base URL it was saved with.
 */
export function providedKeyRequired(
  connection: OperatorModelConnection | undefined,
  fields: ProvidedFields,
): boolean {
  return !connection || !sameBaseUrl(fields.base_url, connection.base_url);
}

export function providedFieldProblems(
  fields: ProvidedFields,
  keyRequired: boolean,
): Partial<Record<ProvidedField, true>> {
  const problems: Partial<Record<ProvidedField, true>> = {};
  if (!fields.name || fields.name.length > OPERATOR_MAX_NAME_CHARS) problems.name = true;
  if (!validBaseUrl(fields.base_url)) problems.base_url = true;
  if ((keyRequired && !fields.key) || /[^\x21-\x7e]/.test(fields.key)) problems.api_key = true;
  return problems;
}

export function newProvidedConnection(fields: ProvidedFields): OperatorModelConnectionCreate {
  return { name: fields.name, base_url: fields.base_url, api_key: fields.key };
}

/**
 * Only what the administrator changed, so a rename reads nothing again and a blank key keeps the
 * stored one.
 */
export function providedChanges(
  connection: OperatorModelConnection,
  fields: ProvidedFields,
): OperatorModelConnectionUpdate {
  const changes: OperatorModelConnectionUpdate = {};
  if (fields.name !== connection.name) changes.name = fields.name;
  if (!sameBaseUrl(fields.base_url, connection.base_url)) changes.base_url = fields.base_url;
  if (fields.key) changes.api_key = fields.key;
  return changes;
}

const usd = (amount: number) => formatUsd(amount, { precise: true });

/** `$3.00 / $15.00`: dollars per million tokens, input then output. */
export function inOutPrice(prices: OperatorModelPrices | undefined): string | null {
  return prices ? `${usd(prices.input_price)} / ${usd(prices.output_price)}` : null;
}

/** Dollars per million tokens, input then output, with the cache prices the listing gives. */
export function pricesText(prices: OperatorModelPrices | undefined, t: Translator): string | null {
  if (!prices) return null;
  const parts = [
    t('adminModels.card.priceInOut', {
      input: usd(prices.input_price),
      output: usd(prices.output_price),
    }),
  ];
  if (prices.cache_read_price !== null) {
    parts.push(t('adminModels.card.priceCacheRead', { amount: usd(prices.cache_read_price) }));
  }
  if (prices.cache_write_price !== null) {
    parts.push(t('adminModels.card.priceCacheWrite', { amount: usd(prices.cache_write_price) }));
  }
  return parts.join(' · ');
}

/** The refusal of a create, a verifying edit or an enable while model connections are off. */
const FEATURE_OFF = 'model_connections_disabled';

/** The refusal of a new Base URL sent without the key. */
const KEY_REQUIRED = 'operator_model_connection_key_required';

/**
 * Not every 403 ends this administrator's access: with model connections off the server refuses to
 * add, verify or enable one.
 */
export function isAccessDenied(cause: unknown): boolean {
  if (!(cause instanceof APIError)) return false;
  return cause.statusCode === 401 || (cause.statusCode === 403 && cause.code !== FEATURE_OFF);
}

const REFUSALS = {
  [FEATURE_OFF]: 'adminModels.error.featureOff',
  operator_model_connection_changed: 'connections.changed',
  [KEY_REQUIRED]: 'adminModels.error.keyRequired',
  model_connection_check_limit: 'connections.limited',
  model_connection_verification_timeout: 'connections.timedOut',
  operator_model_connection_name_taken: 'adminModels.error.nameTaken',
  operator_model_connection_not_found: 'adminModels.error.notFound',
  operator_model_listing_failed: 'adminModels.error.listingFailed',
  operator_model_listing_empty: 'adminModels.error.listingEmpty',
  operator_model_listing_too_long: 'adminModels.error.listingTooLong',
  operator_model_note_unknown_model: 'adminModels.error.noteUnknownModel',
} as const;

/**
 * Kept as a key and its values, so a page that holds the answer says it again after a change of
 * language.
 */
export function providedProblem(cause: unknown): Message {
  if (refusedModels(cause)) return { key: 'adminModels.error.noneUsable' };
  if (invalidFields(cause)) return { key: 'connections.invalid' };
  if (cause instanceof APIError) {
    const taken = takenModel(cause);
    if (cause.code === 'operator_model_model_taken' && taken)
      return {
        key: 'adminModels.error.modelTaken',
        vars: { model: taken.model, name: taken.connection },
      };
    if (Object.hasOwn(REFUSALS, cause.code))
      return { key: REFUSALS[cause.code as keyof typeof REFUSALS] };
    if (cause.statusCode === 504) return { key: 'connections.timedOut' };
    if (cause.statusCode === 429) return { key: 'connections.limited' };
  }
  return cause instanceof APIError
    ? { text: getErrorMessage(cause) }
    : { key: 'adminModels.error.generic' };
}

export function providedFailure(cause: unknown, t: Translator): string {
  return say(t, providedProblem(cause));
}

/** The fields a refused request named, as the form names them. */
export function refusedFields(cause: unknown): Partial<Record<ProvidedField, true>> {
  if (cause instanceof APIError && cause.code === KEY_REQUIRED) return { api_key: true };
  const problems: Partial<Record<ProvidedField, true>> = {};
  for (const field of invalidFields(cause) ?? []) {
    const name = field.split('.')[0] as ProvidedField;
    if (PROVIDED_FIELDS.includes(name)) problems[name] = true;
  }
  return problems;
}

export type ModelNotes = Record<string, ProvidedModelNoteApi>;

/** The notes as they are saved: a model that nothing is said about has none. */
export function sentNotes(notes: ModelNotes): ModelNotes {
  return Object.fromEntries(
    Object.entries(notes)
      .map(([model, note]): [string, ProvidedModelNoteApi] => [
        model,
        { description: note.description.trim(), recommended: note.recommended },
      ])
      .filter(([, note]) => note.description || note.recommended),
  );
}

/** The saved notes with some models recommended, or no longer. */
export function withRecommended(
  notes: ModelNotes,
  recommended: Record<string, boolean>,
): ModelNotes {
  const next = { ...notes };
  for (const [model, wanted] of Object.entries(recommended)) {
    next[model] = { description: next[model]?.description ?? '', recommended: wanted };
  }
  return next;
}

/** The saved notes with some descriptions written anew. */
export function withDescriptions(
  notes: ModelNotes,
  descriptions: Record<string, string>,
): ModelNotes {
  const next = { ...notes };
  for (const [model, description] of Object.entries(descriptions)) {
    next[model] = { description, recommended: next[model]?.recommended ?? false };
  }
  return next;
}

/** What the rows of a usage answer add up to. Input tokens include the cached ones. */
export function usageTotals({ rows }: OperatorModelUsage) {
  const total = { requests: 0, tokens: 0, cost: 0 };
  for (const row of rows) {
    total.requests += row.requests;
    total.tokens += row.input_tokens + row.output_tokens;
    total.cost += row.cost_microusd;
  }
  return total;
}

/** Whether some of the usage is of models without a listed price, which the cost leaves out. */
export function leavesOut({ rows }: OperatorModelUsage, prices: OperatorModelConnection['prices']) {
  return rows.some(({ model }) => !Object.hasOwn(prices, model));
}

/** What each day of the range cost, days without a request included. */
export function costByDay(
  { rows }: OperatorModelUsage,
  from: string,
  to: string,
): { day: string; cost: number }[] {
  const costs = new Map<string, number>();
  for (const row of rows) costs.set(row.day, (costs.get(row.day) ?? 0) + row.cost_microusd);
  const days: { day: string; cost: number }[] = [];
  for (let at = Date.parse(from); at <= Date.parse(to); at += 86_400_000) {
    const day = utcDay(0, at);
    days.push({ day, cost: costs.get(day) ?? 0 });
  }
  return days;
}

/** A UTC day as `YYYY-MM-DD`. */
export function utcDay(daysAgo = 0, now: number = Date.now()): string {
  return new Date(now - daysAgo * 86_400_000).toISOString().slice(0, 10);
}
