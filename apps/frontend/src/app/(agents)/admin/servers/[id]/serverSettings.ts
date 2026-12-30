// What an administrator can set on one server's own page: how many turns it runs, its own values of
// the sandbox settings that every server has, and its lease. The control plane publishes what each
// setting is; the values are read with the servers.

import type { SavedAt, SettingField } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import type { AgentRunnerHost, HostSettingValues } from '@/lib/api/admin';
import type { Configuration, SettingDefinition } from '@/lib/api/adminConfiguration';
import type { ComputeAllocation } from '@/lib/api/compute';

import {
  toField,
  valueFrom,
  type Catalogue,
  type SettingGroup,
  type When,
} from '../../settings/catalogue';

const BY_AUTOSCALING = 'Set by auto-scaling';

export const isAutoscaled = (allocation: ComputeAllocation | null) =>
  allocation?.blocked_reasons.some(({ code }) => code === 'autoscaling_managed') ?? false;

/** Why no setting of the lease can be changed. Null where they can be. */
function whyFixed(allocation: ComputeAllocation): string | null {
  if (allocation.allowed_actions.includes('policy')) return null;
  if (isAutoscaled(allocation)) return BY_AUTOSCALING;
  return 'Cannot be changed now';
}

/** The settings of one machine of the server. */
export interface NodeSettings {
  capacity: SettingGroup[];
  /** The settings that every server has, which this one may have a value of its own for. */
  shared: SettingGroup[];
}

export interface ServerSettings {
  /** By the machine's name. */
  nodes: ReadonlyMap<string, NodeSettings>;
  /** None where the control plane does not say how the lease is set. */
  lease: SettingGroup[];
  catalogue: Pick<Catalogue, 'fields' | 'when'>;
  saved: ReadonlyMap<string, SavedAt>;
}

export const NO_SETTINGS: ServerSettings = {
  nodes: new Map(),
  lease: [],
  catalogue: { fields: [], when: new Map() },
  saved: new Map(),
};

type Definition = { definition: SettingDefinition; group: string; when: When };

const definitionsIn = (groups: Configuration['server']): Definition[] =>
  groups.flatMap(({ title, settings, when }) =>
    settings.map((definition) => ({ definition, group: title, when: when as When })),
  );

/** The settings that every server has and one may have a value of its own for. */
const sharedIn = ({ pages }: Configuration): Definition[] =>
  definitionsIn(pages.flatMap(({ groups }) => groups)).filter(
    // Where new tasks start is one choice for all servers.
    ({ definition: { document, refers_to } }) => document === 'servers' && !refers_to,
  );

const numberIn = (values: HostSettingValues | null | undefined, key: string) => {
  const value = values?.[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
};

/** What a server has for a setting that every server has, and what it still uses. */
function savedOnHost(
  definition: SettingDefinition,
  host: AgentRunnerHost,
  everyServer: HostSettingValues,
): SavedAt {
  const { key } = definition;
  const own = numberIn(host.settings_desired, key);
  const shared = numberIn(everyServer, key) ?? valueFrom(definition, null);
  const value = own ?? shared;
  const inUse = numberIn(host.settings_applied, key);
  return {
    value,
    everyServer: shared,
    own: own !== null,
    revision: host.settings_revision,
    ...(inUse !== null && inUse !== value ? { inUse } : {}),
  };
}

/** How many turns the server runs at once. Without a saved number it has the installation's. */
function savedTurns(
  { slots_desired: saved, slots_total: used, settings_revision: revision }: AgentRunnerHost,
  fixed: boolean,
): SavedAt {
  const value = saved ?? (fixed && used !== null ? used : '');
  return {
    value,
    revision,
    ...(saved !== null && used !== null && used !== saved ? { inUse: used } : {}),
  };
}

/** What stands for the number that the server's installation has. */
function turnsUnset(
  definition: SettingDefinition,
  { slots_desired, slots_total }: AgentRunnerHost,
) {
  if (slots_desired !== null) return definition.unset ?? undefined;
  return slots_total === null ? 'Limit not set' : `${definition.unset}, now ${slots_total}`;
}

function savedOfLease(definition: SettingDefinition, allocation: ComputeAllocation): SavedAt {
  const { policy, policy_revision: revision } = allocation;
  const all: Record<string, unknown> = { ...policy, management_mode: allocation.management_mode };
  return { value: valueFrom(definition, all[definition.key]), revision };
}

/** Grouped by their titles, in the order they are declared in. */
function grouped(fields: { group: string; field: SettingField }[]): SettingGroup[] {
  const groups: SettingGroup[] = [];
  for (const { group, field } of fields) {
    const found = groups.find(({ title }) => title === group);
    if (found) found.fields.push(field);
    else groups.push({ title: group, fields: [field] });
  }
  return groups;
}

export interface ServerValuesRead {
  /** The name that a change is listed under. */
  name: string;
  nodes: { name: string; host: AgentRunnerHost }[];
  allocation: ComputeAllocation | null;
  /** What every server has. */
  everyServer: HostSettingValues;
}

/** A control plane from before these settings, as while it is being updated. */
const saysLease = (configuration: Configuration, allocation: ComputeAllocation | null) =>
  Array.isArray(configuration.lease) && typeof allocation?.policy_revision === 'number';

/** The settings of one server, and what is saved for each. */
export function settingsOf(
  configuration: Configuration,
  { name, nodes, allocation, everyServer }: ServerValuesRead,
): ServerSettings {
  const saved = new Map<string, SavedAt>();
  const when = new Map<string, When>();
  const fields: SettingField[] = [];
  const add = (field: SettingField, value: SavedAt) => {
    fields.push(field);
    saved.set(idOf(field), value);
    return field;
  };
  const server = `Server ${name}`;
  const fixed = isAutoscaled(allocation);
  const shared = sharedIn(configuration);
  const ownSettings = definitionsIn(configuration.server ?? []);

  const byNode = new Map<string, NodeSettings>();
  for (const { name: node, host } of nodes) {
    const path = [nodes.length > 1 ? `${server}, ${node}` : server];
    const place = { document: 'server', host: host.host };
    byNode.set(node, {
      capacity: grouped(
        ownSettings.map(({ definition, group }) => ({
          group,
          field: add(
            {
              ...toField(definition, path),
              ...place,
              unset: turnsUnset(definition, host),
              usedWithout: (host.slots_desired === null && host.slots_total) || undefined,
              readOnly: fixed ? BY_AUTOSCALING : undefined,
            },
            savedTurns(host, fixed),
          ),
        })),
      ),
      shared: grouped(
        shared.map(({ definition, group }) => ({
          group,
          field: add(
            { ...toField(definition, path), ...place },
            savedOnHost(definition, host, everyServer),
          ),
        })),
      ),
    });
  }

  const lease: { group: string; field: SettingField }[] = [];
  if (allocation && saysLease(configuration, allocation)) {
    const place = { allocation: allocation.id, readOnly: whyFixed(allocation) ?? undefined };
    for (const { definition, group, when: on } of definitionsIn(configuration.lease)) {
      const field = { ...toField(definition, [server, 'Lease']), ...place };
      if (on.length) when.set(idOf(field), on);
      lease.push({ group, field: add(field, savedOfLease(definition, allocation)) });
    }
  }
  return {
    nodes: byNode,
    lease: grouped(lease),
    catalogue: { fields, when },
    saved,
  };
}

/** The settings of `host` that it does not use yet, and those it has not said what it uses for. */
export function notInUse(
  { capacity, shared }: NodeSettings,
  saved: ServerSettings['saved'],
  host: AgentRunnerHost,
) {
  const labels = (groups: SettingGroup[], test: (field: SettingField) => boolean) =>
    groups.flatMap(({ fields }) => fields.filter(test).map(({ label }) => label));
  const waits = (field: SettingField) => saved.get(idOf(field))?.inUse !== undefined;
  const unknown = labels(shared, ({ key }) => numberIn(host.settings_applied, key) === null);
  // A number is saved, and the server reports none.
  const turnsUnknown = host.slots_desired !== null && host.slots_total === null;
  return {
    waiting: [
      ...labels(capacity, (field) => turnsUnknown || waits(field)),
      ...labels(shared, waits),
    ],
    unreported: unknown,
  };
}
