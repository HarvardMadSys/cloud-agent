// What auto-scaling needs before it can be on, as far as this page knows. The control plane asks
// for the same as it saves, and for more, such as whether the provider takes the values together.
import type { Needed, ValueReader, ValueRef } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import type { SettingDefinition } from '@/lib/api/adminConfiguration';
import type { ComputeConnection } from '@/lib/api/compute';

import type { Catalogue } from './catalogue';
import type { ServerChoices } from './choices';
import {
  addAccountHref,
  CLOUD_ACCOUNTS,
  editAccountHref,
  SERVER_SETUP,
  SSH_KEYS,
} from './servers/addresses';
import { CLOUDLAB_ADDRESS, ENCRYPTION_KEY } from './servers/missingKeys';
import { needsToken, toDoFirst } from './servers/connectionStates';
import { setupName, setupsMissing, unfitSetup } from './servers/references';

/**
 * What a provider has to be told of every server and may be saved empty, by the last part of the
 * key. `tests/unit/test_web_words.py` compares it with the providers' own forms.
 */
const ASKED_FOR: Record<string, string[]> = {
  cloudlab: ['project', 'profile_project', 'profile_name', 'ssh_username'],
};

/** What a provider is turned on with. */
const TURNED_ON_WITH: Record<string, Needed['place']> = {
  cloudlab: { label: 'CloudLab API address', href: CLOUDLAB_ADDRESS },
};
const NO_VALUE = 'Auto-scaling needs a value.';

const POOL = 'autoscaling';
type Need = Pick<Needed, 'message' | 'place' | 'unsure'> | null;

/** Why the account or the key `id` cannot be used, once they are read. */
function unusable(connections: ServerChoices['connections'], id: string): string | null {
  if (!connections) return null;
  const one = connections.find((connection: ComputeConnection) => connection.id === id);
  if (!one) return 'The one that is chosen is no longer saved.';
  return toDoFirst(one);
}

function providerNeeded(provider: string, { providers }: ServerChoices): Need {
  const place = TURNED_ON_WITH[provider];
  if (!place || !providers || providers.includes(provider)) return null;
  return { message: NO_VALUE, place, unsure: true };
}

/** Without the key no saved credential can be read. */
function credentialsNeeded({ keepsCredentials }: ServerChoices): Need {
  if (keepsCredentials !== false) return null;
  const place = { label: 'Server credential key', href: ENCRYPTION_KEY };
  return { message: NO_VALUE, place, unsure: true };
}

function accountNeeded(account: string, provider: string, { connections }: ServerChoices): Need {
  const label = 'Cloud accounts';
  if (account) {
    const message = unusable(connections, account);
    if (!message) return null;
    const waits = connections?.some((one) => one.id === account && needsToken(one));
    const href = waits ? editAccountHref(account) : CLOUD_ACCOUNTS;
    return { message, place: { label, href }, unsure: true };
  }
  const none = connections && !connections.some(({ provider_id }) => provider_id === provider);
  if (!none) return { message: 'Choose the one that auto-scaling uses.' };
  const place = { label, href: addAccountHref(provider) };
  return { message: 'Add one for auto-scaling to use.', place };
}

function keyNeeded(key: string, { connections }: ServerChoices): Need {
  if (!key) return { message: 'Choose the one that new servers accept.' };
  const message = unusable(connections, key);
  return message ? { message, place: { label: 'SSH keys', href: SSH_KEYS }, unsure: true } : null;
}

function setupsNeeded(chosen: string[], most: number, { setups }: ServerChoices): Need {
  const place = { label: 'Server setup', href: SERVER_SETUP };
  const message = setupsMissing(chosen, most);
  if (message) {
    const canChoose = setups?.some((one) => !chosen.includes(one.id) && !unfitSetup(one));
    return !setups || canChoose ? { message } : { message, place };
  }
  for (const id of setups ? chosen : []) {
    const one = setups?.find((setup) => setup.id === id);
    const unfit = one ? unfitSetup(one) : 'no longer saved';
    const name = one && setups ? setupName(one, setups) : id;
    if (unfit) return { message: `${name} is ${unfit}.`, place, unsure: true };
  }
  return null;
}

/** Each with the setting or the page where it is solved. */
export function poolNeeds(
  { fields, definitions }: Pick<Catalogue, 'fields' | 'definitions'>,
  servers: ServerChoices,
  valueOf: ValueReader,
): Needed[] {
  const found: Needed[] = [];
  const add = (need: Need, ref: ValueRef | undefined) => {
    if (!need || !ref) return;
    const id = idOf(ref);
    found.push({ id, field: fields.find((one) => idOf(one) === id), ...need });
  };
  const pool = (key: string): ValueRef => ({ document: POOL, key });
  /** The setting of a document that names one of its kind. */
  const naming = (document: string, kind: SettingDefinition['refers_to']) =>
    fields.find(
      (one) => one.document === document && definitions.get(idOf(one))?.refers_to === kind,
    );
  const text = (ref: ValueRef | undefined) => String((ref && valueOf(ref)) ?? '');
  const provider = text(pool('provider_id'));
  const most = Number(valueOf(pool('max_hosts')) ?? 0);
  const setups = valueOf(pool('deployment_profiles'));
  const key = naming('compute', 'ssh-key');
  const pinned = naming('servers', 'server');

  add(credentialsNeeded(servers), pool('enabled'));
  add(providerNeeded(provider, servers), pool('provider_id'));
  add(accountNeeded(text(pool('connection_id')), provider, servers), pool('connection_id'));
  add(keyNeeded(text(key), servers), key);
  if (most < 1) add({ message: 'Allow one server or more.' }, pool('max_hosts'));
  const chosen = Array.isArray(setups) ? setups : [];
  add(setupsNeeded(chosen, Math.max(most, 1), servers), pool('deployment_profiles'));
  for (const path of ASKED_FOR[provider] ?? []) {
    const asked = pool(`${provider}.${path}`);
    if (!text(asked)) add({ message: NO_VALUE }, asked);
  }
  if (text(pinned)) {
    add({ message: 'New sandboxes start on one chosen server. Choose Any server.' }, pinned);
  }
  return found;
}
