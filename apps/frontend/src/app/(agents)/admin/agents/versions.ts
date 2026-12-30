import type { SelectItem } from '@/components/ui/selectModel';
import type { AgentRunnerHostPool } from '@/lib/api/admin';
import type { RuntimeUpgradeItem, RuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';

import { runtimeMenu, serverInventory } from '../hosts/format';
import type { NamedHost } from '../hosts/HostSettings';
import { poolHosts } from '../hosts/hostState';
import { compareAgents } from './agentNames';

const NAMED_SERVERS = 2;

/** `runner-a and runner-b`, or how many there are. */
export function namedServers(names: string[]): string {
  return names.length > NAMED_SERVERS ? `${names.length} servers` : names.join(' and ');
}

/** One agent: what its servers hold, what is saved for new tasks and what can be downloaded. */
export interface Agent {
  runtime: string;
  /** On at least one server. */
  versions: string[];
  /** The version chosen for new tasks; empty for each server's default. */
  saved: string;
  servers: NamedHost[];
  /** Null for an agent that only comes with the sandbox image. */
  update: RuntimeUpgradeItem | null;
  releases: RuntimeVersions | null;
}

/** Every server but the disabled ones, under its own name. */
export function agentServers(pool: AgentRunnerHostPool): NamedHost[] {
  return serverInventory(poolHosts(pool), pool.execution_profile ?? 'untrusted-kata-v1').flatMap(
    ({ name, host }) => (host && host.status !== 'disabled' ? [{ name, host }] : []),
  );
}

export function agentsOf(
  servers: NamedHost[],
  selected: Record<string, string>,
  updates: RuntimeUpgradeItem[],
  releases: Record<string, RuntimeVersions>,
): Agent[] {
  const versions = new Map(runtimeMenu(servers.map(({ host }) => host)));
  const known = new Set([
    ...versions.keys(),
    // A saved version stays in view if the last server offering it goes away.
    ...Object.keys(selected),
    ...servers.flatMap(({ host }) => Object.keys(host.runtime_versions ?? {})),
  ]);
  // A vendor's release is on no server until an admin installs it here.
  if (known.size > 0) {
    for (const { runtime, source } of updates) if (source === 'release') known.add(runtime);
  }
  return [...known].sort(compareAgents).map((runtime) => ({
    runtime,
    versions: versions.get(runtime) ?? [],
    saved: selected[runtime] ?? '',
    servers,
    update: updates.find((item) => item.runtime === runtime) ?? null,
    releases: releases[runtime] ?? null,
  }));
}

/** A vendor's own release, which no image carries: without a version it does not run. */
export const isRelease = ({ update }: Agent) => update?.source === 'release';

export const isDownloading = ({ update }: Agent) => update?.upgrade?.state === 'downloading';

/** The saved version is on no server any more. */
export const isUnavailable = ({ saved, versions }: Agent) =>
  saved !== '' && !versions.includes(saved);

/**
 * `version` as the menu names it, where empty is each server's default. Each server runs its own
 * image's, so the label names a version only when they all agree.
 */
export function versionLabel(agent: Agent, version: string): string {
  if (version) return version;
  if (isRelease(agent)) return 'Not installed';
  const defaults = new Set(
    agent.servers.flatMap(({ host }) => host.runtime_versions?.[agent.runtime] ?? []),
  );
  if (defaults.size === 1) return `Default (${[...defaults][0]})`;
  return defaults.size > 1 ? 'Default (varies)' : 'Default';
}

/** npm, or the agent's own vendor. */
function downloadSource({ update }: Agent): string {
  if (update?.source !== 'release') return 'npm';
  return update.publisher ?? 'its publisher';
}

const options = (versions: string[]) =>
  versions.map((version) => ({ value: version, label: version }));

export function versionChoices(agent: Agent): SelectItem[] {
  const { versions, saved, releases } = agent;
  // Releases no server has yet; the saved one keeps its own line.
  const toDownload = (releases?.versions ?? []).filter(
    (version) => !versions.includes(version) && version !== saved,
  );
  const own: SelectItem[] = [
    { value: '', label: versionLabel(agent, '') },
    ...(isUnavailable(agent)
      ? [{ value: saved, label: `${saved} (unavailable)`, disabled: true }]
      : []),
  ];
  if (toDownload.length === 0) return [...own, ...options(versions)];
  const download = {
    label: `Download from ${downloadSource(agent)}`,
    options: options(toDownload),
  };
  // A vendor's release is on no server until it is installed.
  if (versions.length === 0) return [...own, download];
  return [...own, { label: 'On servers', options: options(versions) }, download];
}

/** The servers that start tasks now, which are also the ones an update waits for. */
export const onlineServers = ({ servers }: Agent) =>
  servers.filter(({ host }) => host.status === 'online');

/**
 * Online servers that lack `version`, with what their new tasks run instead: a server that cannot
 * serve the selection falls back to its own default (`resolve_runtime_version`).
 */
export function lacking(agent: Agent, version: string) {
  const { runtime } = agent;
  if (version === '') return [];
  return onlineServers(agent).flatMap(({ name, host }) =>
    (host.runtime_versions_available?.[runtime] ?? []).includes(version)
      ? []
      : [{ name, fallback: host.runtime_versions?.[runtime] ?? null }],
  );
}

/** What new tasks do on the servers that lack `version`; `pending` while it is not saved yet. */
export function lackingLines(agent: Agent, version: string, pending: boolean): string[] {
  const missing = lacking(agent, version);
  const verb = pending ? 'would use' : 'use';
  if (missing.length === 0) return [];
  if (isRelease(agent)) {
    const where = namedServers(missing.map(({ name }) => name));
    return [`Not yet on ${where}: new tasks there cannot run it until it downloads.`];
  }
  if (missing.length > NAMED_SERVERS) {
    return [`Not on ${missing.length} servers: new tasks there ${verb} their default.`];
  }
  return missing.map(
    ({ name, fallback }) => `Not on ${name}: new tasks there ${verb} ${fallback ?? 'its default'}.`,
  );
}

/** What is wrong with the saved version, where something is. */
export function savedVersionWarnings(agent: Agent): string[] {
  if (!isUnavailable(agent)) return lackingLines(agent, agent.saved, false);
  return [
    isRelease(agent)
      ? 'No server holds the saved version. New tasks cannot run it until it downloads again.'
      : 'The saved version is no longer available. Servers use their installed default.',
  ];
}

/** What the lists of releases say of an agent, beside its versions. */
export function releaseNotes({ update, releases }: Agent): string[] {
  const notes: string[] = [];
  if (update?.latest_error) {
    notes.push(`Could not check for a newer version: ${update.latest_error}`);
  } else if (releases?.error) {
    notes.push(`Could not list npm releases: ${releases.error}`);
  }
  if (releases?.deprecated) {
    notes.push(`npm marks this package deprecated: ${releases.deprecated}`);
  }
  return notes;
}

/** On how many of the online servers new tasks get what is saved. */
export function reach(agent: Agent): { text: string; whole: boolean } {
  const { runtime, saved } = agent;
  const online = onlineServers(agent);
  if (online.length === 0) return { text: 'None online', whole: false };
  if (isRelease(agent) && saved === '') return { text: 'Not in use', whole: true };
  const holding = online.filter(({ host }) =>
    saved === ''
      ? host.runtime_versions?.[runtime]
      : host.runtime_versions_available?.[runtime]?.includes(saved),
  );
  const whole = holding.length === online.length;
  return {
    text:
      whole && online.length > 1
        ? `All ${online.length} online`
        : `${holding.length} of ${online.length} online`,
    whole,
  };
}

/** A version an admin asks for, until it is confirmed. */
export interface VersionChange {
  runtime: string;
  /** Empty for each server's default. */
  to: string;
  /** From the menu, from Update, or back to the version before an update. */
  how: 'choose' | 'update' | 'return';
}

/**
 * Whether the servers download it first. Any agent without updates can only take what its servers
 * already have.
 */
export function downloads(agent: Agent, { how, to }: VersionChange): boolean {
  if (how !== 'choose') return how === 'update';
  if (agent.update === null || to === '') return false;
  return !agent.versions.includes(to) || lacking(agent, to).length > 0;
}
