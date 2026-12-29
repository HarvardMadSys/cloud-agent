import type { ComputeConnection, ComputeField, ComputeProvider } from '@/lib/api/compute';

import { initialFields } from '../../hosts/compute-ui';
import { credentialChoice } from '../../hosts/ComputeCredentials';
import { missingSettings, settingShown, SIGN_IN_KEY, signInKey } from '../../hosts/SettingsSummary';
import type { ServerChoices } from '../../reads/connections';
import { firstMode, type ServerDraft, type ServerMode } from './serverDraft';

const OWN_SERVER = 'existing_ssh';

/** Where CloudLab's small-lan profile, and deploy/cloudlab/cloud-agent-node.py, mount the disk. */
export const CLOUDLAB_DATA_MOUNT = '/mydata';

const ACCOUNT = 'account';

/**
 * The provider's fields this server uses: those of its mode, less the ones setup needs when it only
 * tracks the resource. Each one set in Settings goes in `saved`; the form shows it and sends none,
 * and the control plane fills it.
 */
function serverFields(provider: ComputeProvider, mode: ServerMode, observeOnly: boolean) {
  const used = provider.fields.filter(
    (field) =>
      (!field.modes || field.modes.includes(mode)) && !(observeOnly && field.deployment_only),
  );
  return {
    asked: used.filter((field) => !field.setting),
    saved: used.filter((field) => field.setting),
  };
}

/** What this kind of server is, and what it gets without being asked. */
function serverKind(
  { catalog, connections }: ServerChoices,
  provider: ComputeProvider,
  { mode: chosen, observeOnly }: ServerDraft,
) {
  const mode = chosen && provider.modes.includes(chosen) ? chosen : firstMode(provider);
  const { asked, saved } = serverFields(provider, mode, observeOnly);
  // Every server signs in with the one SSH key named in the settings.
  const signIn = signInKey(catalog, provider, connections, observeOnly);
  const settings: Record<string, string> = Object.fromEntries(
    saved.map((field) => [field.key, settingShown(field)]),
  );
  if (signIn.needed) settings[SIGN_IN_KEY] = signIn.key?.id ?? '';
  return { provider, mode, asked, saved, signIn, settings };
}

/** The account a cloud server is leased with. An own server has none. */
function accountOf(connections: ComputeConnection[], provider: ComputeProvider, chosen: string) {
  const cloud = provider.id !== OWN_SERVER;
  const accounts = cloud
    ? connections.filter(({ provider_id }) => provider_id === provider.id)
    : [];
  const id = credentialChoice(chosen, accounts);
  const account = accounts.find((saved) => saved.id === id);
  // One of several has still to be chosen: pressing the button says so.
  const usable = account ? account.status === 'verified' : !cloud || accounts.length > 0;
  return { cloud, accounts, account, usable };
}

/** The server that a draft adds, with what the settings give it now, and whether it can be sent. */
export function serverOffer(choices: ServerChoices, draft: ServerDraft) {
  const { catalog, connections } = choices;
  // Providers first, then the machine an administrator brings.
  const providers = [...catalog.providers].sort(
    (a, b) => Number(a.id === OWN_SERVER) - Number(b.id === OWN_SERVER),
  );
  const provider = providers.find(({ id }) => id === draft.providerId) ?? providers.at(0);
  if (!provider) return null;
  const kind = serverKind(choices, provider, draft);
  const account = accountOf(connections, provider, draft.account);
  const created = kind.mode === 'provision';
  return {
    providers,
    ...kind,
    ...account,
    values: { ...initialFields(provider.fields), ...draft.values },
    // Follows the kind of server until one is typed.
    folder: draft.folder ?? (provider.id === 'cloudlab' && created ? CLOUDLAB_DATA_MOUNT : ''),
    // A node the provider creates may prepare its own storage: nothing to ask.
    preparedFolder: (created && provider.provision_storage_path) || null,
    blocked:
      missingSettings(kind.saved).length > 0 ||
      (kind.signIn.needed && !kind.signIn.key) ||
      !account.usable ||
      (!draft.observeOnly && catalog.deployment_profiles.length === 0),
  };
}

export type ServerOffer = NonNullable<ReturnType<typeof serverOffer>>;

const labelOf = (key: string, fields: ComputeField[]) =>
  ({ [SIGN_IN_KEY]: 'SSH key', [ACCOUNT]: 'Account' })[key] ??
  fields.find((field) => field.key === key)?.label ??
  key;

/** The keys of what differs between two answers of the settings. */
export const changedKeys = (before: Record<string, string>, now: Record<string, string>) =>
  [...new Set([...Object.keys(before), ...Object.keys(now)])].filter(
    (key) => (before[key] ?? '') !== (now[key] ?? ''),
  );

/** The names of what a server would get other than what `offer` shows. */
export function changedSince(offer: ServerOffer, now: ServerOffer): string[] {
  const shown = (of: ServerOffer) => ({ ...of.settings, [ACCOUNT]: of.account?.id ?? '' });
  const fields = [...now.saved, ...offer.saved];
  return changedKeys(shown(offer), shown(now)).map((key) => labelOf(key, fields));
}
