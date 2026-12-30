// The cloud accounts, SSH keys and server setups that a setting can name, each with why it cannot
// be chosen, so that a row says so before the server refuses it.
import type { SettingField } from '@/components/features/admin/values/types';
import type { ComputeConnection, ComputeSetup } from '@/lib/api/compute';

import { unchecked } from './connectionStates';

type Choices = NonNullable<SettingField['choices']>;

const SSH = 'existing_ssh';

const withReason = (value: string, name: string, reason?: string): Choices[number] =>
  reason ? { value, label: `${name} (${reason})`, name, disabled: true } : { value, label: name };

function connectionChoices(
  connections: readonly ComputeConnection[] | null,
  saved: string,
  { of, gone }: { of: (connection: ComputeConnection) => boolean; gone: string },
): Choices {
  const choices = (connections ?? [])
    .filter(of)
    .map((one) => withReason(one.id, one.name, unchecked(one)));
  if (!saved || choices.some(({ value }) => value === saved)) return choices;
  // Until they are read nobody knows that it is gone.
  return [...choices, { value: saved, label: connections ? gone : saved }];
}

/** The accounts of one provider, and the saved one whatever became of it. */
export const accountChoices = (
  connections: readonly ComputeConnection[] | null,
  provider: string,
  saved: string,
) =>
  connectionChoices(connections, saved, {
    of: ({ provider_id }) => provider_id === provider,
    gone: 'An account that is no longer saved',
  });

/** The SSH keys, and the saved one whatever became of it. */
export const sshKeyChoices = (connections: readonly ComputeConnection[] | null, saved: string) =>
  connectionChoices(connections, saved, {
    of: ({ provider_id }) => provider_id === SSH,
    gone: 'A key that is no longer saved',
  });

/** A setup's name, with its ID where others have the name too: each prepare run numbers from 1. */
export const setupName = ({ id, label }: ComputeSetup, setups: readonly ComputeSetup[]) =>
  setups.some((other) => other.label === label && other.id !== id) ? `${label} · ${id}` : label;

/** Why auto-scaling cannot take a setup. */
export function unfitSetup({
  ready,
  pending,
  autoscaling,
  servers,
}: ComputeSetup): string | undefined {
  if (pending) return 'being prepared';
  if (!ready) return 'not ready';
  // One that auto-scaling has is used by servers of the pool alone.
  return servers.length && !autoscaling ? `used by ${servers[0].name}` : undefined;
}

/** The server setups that auto-scaling can take, and those in its list whatever became of them. */
export function setupChoices(
  setups: readonly ComputeSetup[] | null,
  chosen: readonly string[],
): Choices {
  if (!setups) return chosen.map((value) => ({ value, label: value }));
  const known = new Set(setups.map(({ id }) => id));
  return [
    ...setups.map((one) => withReason(one.id, setupName(one, setups), unfitSetup(one))),
    ...chosen.filter((id) => !known.has(id)).map((id) => withReason(id, id, 'no longer saved')),
  ];
}

/** How many setups are chosen and needed, while they are enough, and those that servers use. */
export function setupsInWords(
  chosen: readonly string[],
  servers: number,
  setups: readonly ComputeSetup[] | null,
): string | null {
  const enough = servers > chosen.length ? '' : `${chosen.length} chosen, ${servers} needed.`;
  const all = setups ?? [];
  const inUse = all
    .filter((one) => one.autoscaling && one.servers.length)
    .map((one) => `${setupName(one, all)} (${one.servers.map(({ name }) => name).join(', ')})`);
  return [enough, inUse.length ? `In use now: ${inUse.join(', ')}.` : ''].filter(Boolean).join(' ');
}

/** What to know about a list with fewer setups than the servers that the pool may have. */
export function setupsMissing(chosen: readonly string[], servers: number): string | null {
  if (!(servers > chosen.length)) return null;
  const need =
    servers === 1 ? '1 server needs 1 setup' : `${servers} servers need ${servers} setups`;
  return `Up to ${need}, and the list has ${chosen.length || 'none'}.`;
}
