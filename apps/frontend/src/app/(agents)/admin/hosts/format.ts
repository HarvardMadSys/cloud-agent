// Cell formatting for the host table.
//
// **A separate module because `page.tsx` may not export anything else.** Next
// type-checks a page's exports against a fixed shape, so a named helper
// exported beside the default component fails the build — and it fails at
// `next build`, not in lint, tests or `tsc --noEmit`. Tested directly here
// rather than through the rendered table, which is what the extra exports were
// for.

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';

import { serverName } from '../serverName';
import { shortAge } from '../shared';
import type { HostState } from './hostState';

type StatedHost = Pick<HostState, 'status'> & Partial<HostState>;

/** What holds a host from new turns; null for one that nothing holds. */
function heldBy(host: StatedHost): 'removing' | 'updating' | 'paused' | null {
  if (host.status !== 'draining') return null;
  if (host.removal_pending) return 'removing';
  return host.drain_fence_active ? 'updating' : 'paused';
}

/**
 * A host's status as an operator reads it.
 *
 * `draining` is also the step a removal or a deployment takes while running
 * turns finish. Those are named by what they are on the way to, and only a
 * drain that is neither reads as paused. The control plane never calls a held
 * host offline, so the label says itself that one does not answer.
 */
export function hostStatusLabel(host: StatedHost): string {
  const held = heldBy(host);
  if (held === null) return host.status;
  return host.silentMs ? `${held} · silent ${shortAge(host.silentMs / 1000)}` : held;
}

/** Whether an administrator holds the host from new turns, and nothing else does. */
export const isPaused = (host: StatedHost) => heldBy(host) === 'paused';

/** A repeating interval in the largest whole unit: "every 2 minutes", "every hour". */
export function everyInterval(seconds: number): string {
  const [count, unit] =
    seconds >= 3600 && seconds % 3600 === 0
      ? [seconds / 3600, 'hour']
      : seconds >= 60 && seconds % 60 === 0
        ? [seconds / 60, 'minute']
        : [seconds, 'second'];
  return count === 1 ? `every ${unit}` : `every ${count} ${unit}s`;
}

/**
 * Every (runtime, versions) pair the pool as a whole offers.
 *
 * Unioned across hosts because the selection is deployment-wide while the menus
 * are per-image: with two hosts on different images, a version only one of them
 * holds is still selectable — the claim falls back on the host that lacks it
 * rather than refusing, which is the documented behaviour and better than
 * hiding the option. Sorted so the list does not reshuffle between polls.
 */
export function runtimeMenu(hosts: AgentRunnerHost[]): [string, string[]][] {
  const menu = new Map<string, string[]>();
  for (const host of hosts) {
    for (const [runtime, versions] of Object.entries(host.runtime_versions_available ?? {})) {
      const seen = menu.get(runtime) ?? [];
      // Order is the image's — default first — and preserved for the host that
      // introduced each version, so the first option is a real default.
      menu.set(runtime, [...seen, ...versions.filter((v) => !seen.includes(v))]);
    }
  }
  return [...menu.entries()].sort(([a], [b]) => a.localeCompare(b));
}

/** Physical inventory only. Deployment IDs remain the targets for every action. */
function groupHosts<Host extends AgentRunnerHost>(hosts: Host[]): [string, Host[]][] {
  const groups = new Map<string, Host[]>();
  for (const host of hosts) {
    const server = serverName(host.host, host.labels?.physical_host);
    const deployments = groups.get(server) ?? [];
    deployments.push(host);
    groups.set(server, deployments);
  }
  return [...groups.entries()];
}

/** A server exposes one executor for new chats; its other enrollments stay in the API. */
export function serverInventory<Host extends AgentRunnerHost>(hosts: Host[], profile: string) {
  return groupHosts(hosts).map(([name, members]) => {
    const compatible = members.filter(
      (host) => profile === 'trusted-v1' || host.sandbox_runtime === 'io.containerd.kata.v2',
    );
    // Stable across heartbeat ordering. Preserve a current selection on this
    // server, otherwise use an online executor before an unavailable one, and of these one that
    // an administrator can put back to work.
    const ranked = [...compatible].sort(
      (a, b) =>
        Number(b.status === 'online') - Number(a.status === 'online') ||
        Number(isPaused(b)) - Number(isPaused(a)) ||
        Number(isReporting(b)) - Number(isReporting(a)) ||
        Number(b.active) - Number(a.active) ||
        a.host.localeCompare(b.host),
    );
    const host = ranked[0];
    return {
      name,
      host,
      /** The enrollments that can take this deployment's sandboxes, `host` first. */
      compatible: ranked,
      // Every enrollment behind this physical name, for the capacity columns:
      // one member's CPU is the machine's, but retained sandboxes are counted
      // across all of them, and a previous enrollment's containers are real.
      members,
    };
  });
}

/** Statuses in which an enrollment is still reporting in. */
const REPORTING_STATUSES = new Set(['online', 'draining']);

/**
 * Whether this enrollment is still reporting in.
 *
 * The one definition of it on this page. `draining` counts: it is an operator's
 * instruction to stop taking work, not silence — the machine is still there and
 * still sending its load. One that went silent keeps that status, and does not.
 */
export function isReporting(host: StatedHost): boolean {
  return REPORTING_STATUSES.has(host.status) && !host.silentMs;
}

/**
 * The enrollments a capacity curve may be drawn from.
 *
 * A physical name groups identities for display, and the rows behind it are
 * not all machines someone can look at. Two rules, in order:
 *
 *   * **A removed enrollment is never offered.** Its row survives on purpose —
 *     attempts name it and its history stays in the API — but its credential
 *     is revoked. Offering it is how a retired environment came to look like a
 *     second one.
 *   * **While any enrollment is reporting, only the reporting ones are
 *     offered.** A row that has stopped heartbeating under a name this machine
 *     no longer answers to is the machine's previous identity, not a second
 *     environment: the same box, renamed, whose old row the reaper marked
 *     offline and nothing cleans up. Its curve is the same machine's, before
 *     the rename, so nothing is lost by leaving it out of a picker.
 *
 * When *nothing* is reporting the fallback is deliberate: every non-removed
 * enrollment stays available, so a machine that is rebooting can still show
 * its last curve with the stale marker that says how old it is.
 */
export function curveSourceHosts(members: AgentRunnerHost[]): AgentRunnerHost[] {
  const live = members.filter((member) => member.status !== 'disabled');
  const reporting = live.filter((member) => isReporting(member));
  return reporting.length > 0 ? reporting : live;
}

/**
 * Which enrollment a curve opens on.
 *
 * The row's CPU and memory come from `preferredHost`, so the curve starts
 * there — unless that reading came from an environment this list does not
 * offer, in which case the representative stands in. Returns null when the
 * server has no environment a curve could be drawn from at all.
 */
export function curveSource(
  members: AgentRunnerHost[],
  preferredHost: string | null,
  representativeHost: string | null | undefined,
): AgentRunnerHost | null {
  const offered = curveSourceHosts(members);
  return (
    offered.find((member) => member.host === preferredHost) ??
    offered.find((member) => member.host === representativeHost) ??
    offered[0] ??
    null
  );
}

/** The hosts new sandboxes can be sent to. */
export function placementHosts(
  hosts: AgentRunnerHost[],
  inventory: ComputeServerSnapshot | null,
  profile: string,
): AgentRunnerHost[] {
  return hosts.filter(
    (host) =>
      inventory?.hosts.find((resource) => resource.host === host.host)?.allows_new_groups !==
        false &&
      host.enrolled &&
      host.status === 'online' &&
      (profile === 'trusted-v1' || host.sandbox_runtime === 'io.containerd.kata.v2'),
  );
}

/** The placement shown while the chosen server cannot take new sandboxes. */
export const UNAVAILABLE_PLACEMENT = {
  value: '__unavailable__',
  label: 'Selected server unavailable',
  disabled: true,
};

/** Where SSH reaches a machine, and as whom. Null while its provider has not said. */
export function addressOf({
  username,
  address,
  port,
}: ComputeAllocation['nodes'][number]): string | null {
  if (!address) return null;
  return `${username ? `${username}@` : ''}${address}${port && port !== 22 ? `:${port}` : ''}`;
}

/**
 * A placement target by its allocation or server name, with the enrollment
 * when the name covers several.
 */
export function placementLabel(
  host: string,
  servers: { name: string; members: { host: string }[] }[],
  inventory: ComputeServerSnapshot | null,
): string {
  const physicalName = servers.find((server) =>
    server.members.some((member) => member.host === host),
  )?.name;
  const allocationId = inventory?.hosts.find((item) => item.host === host)?.allocation_id;
  const allocation = inventory?.allocations.find((item) => item.id === allocationId);
  if (allocation) {
    const allocationHosts = allocation.nodes.flatMap((node) => node.hosts);
    return allocationHosts.length > 1 ? `${allocation.name} / ${host}` : allocation.name;
  }
  return physicalName && physicalName !== host ? `${physicalName} / ${host}` : host;
}
