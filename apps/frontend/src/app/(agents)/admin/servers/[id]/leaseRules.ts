// What goes together in the settings of a lease. The control plane checks the same rules; here they
// are said while a value is entered.

import type {
  Change,
  SettingField,
  SettingValue,
  ValueRef,
} from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';

import type { ServerSettings } from './serverSettings';

export const SAVING_THE_LEASE =
  'Saving asks the provider for nothing. The end of the lease moves once the provider confirms an extension.';

/** What decides whether, when and for how long the provider is asked for more time. */
const ABOUT_THE_END = new Set([
  'management_mode',
  'enabled',
  'reason',
  'renew_before_seconds',
  'extend_to_horizon_seconds',
]);
export const isAboutTheEnd = ({ document, key }: ValueRef) =>
  document === 'lease' && ABOUT_THE_END.has(key);

/** Replacing the node takes longer than renewing its lease, so it starts earlier. */
const LEAST_WITH_REPLACEMENT = { renew_before_seconds: 10_800, extend_to_horizon_seconds: 14_400 };

/** What else changes with a setting of the lease: each is a change of its own in the review. */
export function changesWith(
  { document, key }: SettingField,
  to: SettingValue,
  valueOf: (key: string) => SettingValue | undefined,
): Record<string, SettingValue> {
  if (document !== 'lease') return {};
  const off = (...keys: string[]) =>
    Object.fromEntries(keys.filter((one) => valueOf(one) === true).map((one) => [one, false]));
  if (key === 'management_mode' && to !== 'manage') return off('enabled', 'rotation_enabled');
  if (key === 'enabled' && to === false) return off('rotation_enabled');
  if (key !== 'rotation_enabled' || to !== true) return {};
  return Object.fromEntries(
    Object.entries(LEAST_WITH_REPLACEMENT).filter(([one, least]) => Number(valueOf(one)) < least),
  );
}

/**
 * Why the control plane refuses values of the lease that do not go together, by the setting it says
 * it at, in its words (`RenewalPolicy` and `LeaseDocument`).
 */
export function leaseRefusals(value: (key: string) => SettingValue | undefined) {
  const refused: Record<string, string> = {};
  const seconds = (key: string) => Number(value(key));
  const inOrder =
    seconds('extend_to_horizon_seconds') > seconds('renew_before_seconds') &&
    seconds('renew_before_seconds') > seconds('stop_new_groups_before_seconds') &&
    seconds('stop_new_groups_before_seconds') >= seconds('stop_claims_before_seconds');
  if (!inOrder) {
    refused.renew_before_seconds =
      'Extend by must be longer than Ask before the end, that longer than Refuse sandboxes before ' +
      'the end, and that not shorter than Refuse turns before the end.';
  }
  if (value('enabled')) {
    if (!String(value('reason') ?? '').trim()) {
      refused.reason = 'Enter the reason given to the provider.';
    }
    if (value('management_mode') !== 'manage') {
      refused.enabled =
        'Only a lease this deployment manages, and has read completely, is renewed.';
    }
  }
  const types = (value('node_types') ?? []) as string[];
  if (value('rotation_enabled') && (!value('enabled') || !types.length)) {
    refused.rotation_enabled =
      'Replacing the node needs Renew automatically and one node type or more.';
  }
  if (new Set(types).size !== types.length) refused.node_types = 'Name each node type once.';
  return refused;
}

/**
 * The same for what is entered, by the `idOf` each setting. Nothing while no change is one of the
 * lease: what is saved was accepted.
 */
export function refusedTogether(
  { catalogue: { fields }, saved }: ServerSettings,
  changes: Change[],
): Record<string, string> {
  const entered = new Map(changes.map((change) => [idOf(change), change]));
  const ofLease = new Map(
    fields.filter(({ document }) => document === 'lease').map((field) => [field.key, field]),
  );
  if (![...ofLease.values()].some((field) => entered.has(idOf(field)))) return {};
  const refused = leaseRefusals((key) => {
    const field = ofLease.get(key);
    if (!field) return undefined;
    const change = entered.get(idOf(field));
    return change ? (change.to ?? field.default) : saved.get(idOf(field))?.value;
  });
  return Object.fromEntries(
    Object.entries(refused).flatMap(([key, message]) => {
      const field = ofLease.get(key);
      return field ? [[idOf(field), message]] : [];
    }),
  );
}
