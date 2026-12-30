// The settings of one server and its lease for tests of its page: what the control plane says they
// are, and a stand-in that saves them into the pool and the servers that the page reads.

import { vi } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import {
  getConfiguration,
  getSettingHistory,
  saveConfiguration,
  type ConfigurationChange,
  type SavedConfiguration,
} from '@/lib/api/adminConfiguration';
import type { ComputeAllocation } from '@/lib/api/compute';
import { configurationOf } from '@/test/settings';

import { answerPool, host, pool } from '../poolTestFixtures';

type Values = Record<string, number>;

/** What every sandbox setting is without a saved value, as a server reports using it. */
export const USED = Object.fromEntries(
  configurationOf()
    .pages.flatMap(({ groups }) => groups.flatMap(({ settings }) => settings))
    .filter(({ document, refers_to }) => document === 'servers' && !refers_to)
    .map(({ key, default: usual }) => [key, usual as number]),
);

/** A host that uses what is saved for it and for every server. */
export const settledHost = (over: Partial<AgentRunnerHost> = {}, everyServer: Values = {}) =>
  host({
    settings_revision: 3,
    settings_desired: {},
    settings_applied: { ...USED, ...everyServer, ...(over.settings_desired ?? {}) },
    ...over,
  }) as unknown as AgentRunnerHost;

/**
 * Answers the page from these servers and saves into them, which `servers` is then. A test says
 * itself what happens to one save with `mockRejectedValueOnce`.
 */
export function answerSettings({
  hosts = [settledHost()],
  allocations = [],
  everyServer = {},
}: {
  hosts?: AgentRunnerHost[];
  allocations?: ComputeAllocation[];
  everyServer?: Values;
} = {}) {
  const servers = { hosts, allocations, everyServer };
  const answer = () =>
    answerPool({ ...pool(servers.hosts), host_settings: servers.everyServer }, servers.allocations);

  function saveHost(name: string, changes: Record<string, unknown>) {
    const before = servers.hosts.find((one) => one.host === name)!;
    const { slots, ...own } = changes;
    const desired = { ...before.settings_desired, ...own };
    const next = {
      ...before,
      slots_desired: 'slots' in changes ? (slots as number | null) : before.slots_desired,
      settings_desired: Object.fromEntries(
        Object.entries(desired).filter(([, value]) => value !== null),
      ) as Values,
      settings_revision: before.settings_revision + 1,
    };
    servers.hosts = servers.hosts.map((one) => (one === before ? next : one));
    const was: Record<string, unknown> = {
      ...before.settings_desired,
      slots: before.slots_desired,
    };
    return { was, revision: next.settings_revision };
  }

  function saveLease(id: string, changes: Record<string, unknown>) {
    const before = servers.allocations.find((one) => one.id === id)!;
    const { management_mode: mode = before.management_mode, ...policy } = changes;
    const next = {
      ...before,
      management_mode: mode as ComputeAllocation['management_mode'],
      policy: { ...before.policy, ...policy } as ComputeAllocation['policy'],
      policy_revision: before.policy_revision + 1,
    };
    servers.allocations = servers.allocations.map((one) => (one === before ? next : one));
    const was: Record<string, unknown> = {
      ...before.policy,
      management_mode: before.management_mode,
    };
    return { was, revision: next.policy_revision };
  }

  vi.mocked(getConfiguration)
    .mockReset()
    .mockImplementation(async () => configurationOf());
  vi.mocked(getSettingHistory).mockReset().mockResolvedValue({ changes: [], next_before: null });
  vi.mocked(saveConfiguration)
    .mockReset()
    .mockImplementation(async ({ documents }: ConfigurationChange) => {
      const saved = documents.map(({ document, host: name, allocation_id: id, changes }) => {
        const { was, revision } = id ? saveLease(id, changes) : saveHost(name!, changes);
        return {
          document,
          host: name ?? null,
          allocation_id: id ?? null,
          revision,
          changes: Object.entries(changes).map(([key, value]) => ({
            key,
            value,
            previous: was[key] ?? null,
            secret: false,
            final: null,
            previous_cut: null,
          })),
        };
      });
      answer();
      return { documents: saved } as SavedConfiguration;
    });
  answer();
  return servers;
}

/** What the page has asked to save, without the revision of each setting. */
export const savesSent = () =>
  vi.mocked(saveConfiguration).mock.calls.map(([{ note, documents }]) => ({
    ...(note ? { note } : {}),
    documents: documents.map(({ reviewed: _, ...rest }) => rest),
  }));
