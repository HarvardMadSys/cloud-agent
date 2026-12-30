// What the settings of auto-scaling have to do with each other, and with those of new servers.
import type {
  Change,
  SettingField,
  SettingValue,
  ValueReader,
  ValueRef,
} from '@/components/features/admin/values/types';
import { countOf, idOf, sameValue } from '@/components/features/admin/values/words';

import type { Catalogue } from './catalogue';
import { withNone, type ServerChoices } from './choices';
import { outOfOrder, publishedOrders, renewalOrders, type Order } from './inOrder';
import type { poolNeeds } from './poolNeeds';
import { isObject } from './servers/nodeTypes';
import { accountChoices, setupsInUse, setupsInWords } from './servers/references';

const POOL = 'autoscaling';
const pool = (key: string): ValueRef => ({ document: POOL, key });
const ENABLED = pool('enabled');
const PROVIDER = pool('provider_id');
const ACCOUNT = pool('connection_id');
const FOLDER = pool('sandbox_storage_path');
const FEWEST = pool('min_hosts');
const MOST = pool('max_hosts');
const SETUPS = pool('deployment_profiles');
const PARAMETERS = pool('cloudlab.bindings');
const renewal = (key: string) => pool(`renewal_policy.${key}`);
const RENEWS = renewal('enabled');
const REASON = renewal('reason');
const ORDERS: Order[] = [{ more: MOST, less: FEWEST, orAsMuch: true }, ...renewalOrders(renewal)];

/** The accounts of the provider that is chosen, and the saved one while it can still be used. */
function accountsNow(saved: string, valueOf: ValueReader, { connections = null }: ServerChoices) {
  const provider = String(valueOf(PROVIDER) ?? '');
  const isOther = (connections ?? []).some(
    ({ id, provider_id }) => id === saved && provider_id !== provider,
  );
  return withNone(accountChoices(connections, provider, isOther ? '' : saved));
}

/** The pool changes its provider only while it has no server. */
const providerField = (field: SettingField, { poolInUse }: ServerChoices): SettingField => ({
  ...field,
  readOnly: field.readOnly ?? (poolInUse ? 'Remove every server of the pool first' : undefined),
  warnInReview: () =>
    'The pool grows with the new provider. The old provider’s settings do not carry over.',
});

const setupsIn = (value: SettingValue | undefined) => (Array.isArray(value) ? value : []);

/**
 * The list of setups, with how many are chosen and needed whether or not the pool is on, unless
 * its refusal says that. The switch says it with the way to them.
 */
function setupsField(
  field: SettingField,
  valueOf: ValueReader,
  { setups }: ServerChoices,
  { most: savedMost, chosen: savedList }: { most: SettingValue | undefined; chosen: SettingValue },
) {
  const most = Number(valueOf(MOST) ?? 0);
  return {
    ...field,
    note: (value: SettingValue) => {
      const chosen = setupsIn(value);
      const isRefused =
        most > chosen.length && Number(savedMost) === most && !sameValue(value, savedList);
      const count = isRefused || Number.isNaN(most) ? null : setupsInWords(chosen, most);
      return [count, setupsInUse(setups ?? null)].filter(Boolean).join(' ');
    },
  };
}

/** What auto-scaling needs, whose code comes after the page. */
export type NeedsOfPool = typeof poolNeeds;

/** A setting of the pool with what is entered for others: its default, choices and warnings. */
export function poolField(
  catalogue: Catalogue,
  servers: ServerChoices,
  savedOf: (field: SettingField) => SettingValue,
  needsOf: NeedsOfPool | undefined,
) {
  const { definitions } = catalogue;
  return (field: SettingField, valueOf: ValueReader): SettingField => {
    if (field.document !== POOL) return field;
    const { default_from: from, refers_to: reference } = definitions.get(idOf(field)) ?? {};
    if (from) {
      const value = valueOf({ document: from, key: field.key });
      if (value === undefined || sameValue(value, field.default)) return field;
      return { ...field, default: value };
    }
    if (reference === 'account') {
      return { ...field, choices: accountsNow(String(savedOf(field)), valueOf, servers) };
    }
    if (reference === 'server-setup') {
      const most = catalogue.fields.find((one) => idOf(one) === idOf(MOST));
      const saved = { most: most && savedOf(most), chosen: savedOf(field) };
      return setupsField(field, valueOf, servers, saved);
    }
    if (field.key === ENABLED.key)
      return { ...field, needs: needsOf?.(catalogue, servers, valueOf) };
    if (field.key === PROVIDER.key) return providerField(field, servers);
    if (field.key !== FOLDER.key) return field;
    const folder = servers.folders?.[String(valueOf(PROVIDER) ?? '')];
    return folder ? { ...field, unset: `${folder}, prepared by each new server` } : field;
  };
}

/** An account belongs to one provider: it goes when another is chosen, and comes back with it. */
export function accountWith(
  { fields }: Catalogue,
  savedOf: (field: SettingField) => SettingValue,
  field: SettingField,
  to: SettingValue | null | undefined,
): [SettingField, null | undefined][] {
  if (idOf(field) !== idOf(PROVIDER)) return [];
  const account = fields.find((one) => idOf(one) === idOf(ACCOUNT));
  const isSaved = to === undefined || (to ?? field.default) === savedOf(field);
  return account ? [[account, isSaved ? undefined : null]] : [];
}

/**
 * The change with which a pool that is on stores the defaults of now, for every setting of it that
 * has no value. One that is off follows them.
 */
export function keepsDefaults(changes: Change[], valueOf: ValueReader): Change | undefined {
  if (valueOf(ENABLED) !== true) return undefined;
  const ours = changes.filter(({ document }) => document === POOL);
  return [ENABLED.key, PROVIDER.key]
    .map((key) => ours.find((change) => change.key === key))
    .concat(ours)
    .find((change) => change !== undefined);
}

/** Who goes on with the earlier values after `changes` to what new servers start from. */
export function keepTheirs(
  changes: Change[],
  { fields }: Catalogue,
  followsDefault: (field: SettingField) => boolean | undefined,
): string | null {
  // COMPAT(remove-after=2027-01-31): a control plane of before 2026-12-30 does not say which ones
  // follow. A later one always has some: those of the provider that is not chosen.
  const isTold = fields.some(followsDefault);
  const changed = new Set(changes.map(idOf));
  const starts = fields.filter((one) => one.appliesTo === 'New servers' && changed.has(idOf(one)));
  if (!starts.length) return null;
  const poolKeeps = starts.some(({ document, key }) => {
    const twin = fields.find((one) => idOf(one) === idOf(pool(key)));
    return document !== POOL && twin && !changed.has(idOf(twin)) && !followsDefault(twin);
  });
  return `Servers already added keep theirs${isTold && poolKeeps ? ', and so does auto-scaling' : ''}.`;
}

/** What does not fit together, each at the setting to correct. */
export function unfitTogether(
  changes: Change[],
  { fields }: Pick<Catalogue, 'fields'>,
  valueOf: ValueReader,
): Record<string, string> {
  return {
    ...outOfOrder([...publishedOrders(fields), ...ORDERS], changes, fields, valueOf),
    ...unfitPool(changes, valueOf),
  };
}

function unfitPool(changes: Change[], valueOf: ValueReader): Record<string, string> {
  const changed = new Set(changes.map(idOf));
  const isChanged = (one: ValueRef) => changed.has(idOf(one));
  const found: Record<string, string> = {};
  const most = Number(valueOf(MOST));
  const chosen = setupsIn(valueOf(SETUPS));
  if (most > chosen.length) {
    if (isChanged(MOST)) found[idOf(MOST)] = `Needs ${countOf(most, 'server setup')}.`;
    else if (isChanged(SETUPS)) found[idOf(SETUPS)] = setupsInWords(chosen, most);
  }
  if (valueOf(RENEWS) === true && !valueOf(REASON) && (isChanged(RENEWS) || isChanged(REASON))) {
    found[idOf(REASON)] = 'Enter the reason given to the provider.';
  }
  const parameters = valueOf(PARAMETERS);
  if (parameters && !isObject(String(parameters)) && isChanged(PARAMETERS)) {
    found[idOf(PARAMETERS)] = 'Enter a JSON object, such as {"name": "value"}.';
  }
  return found;
}
