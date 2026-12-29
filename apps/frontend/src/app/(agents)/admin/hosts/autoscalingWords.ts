// Auto-scaling in words: what its figure over the list of servers and the drawer behind it say.
import type { StatusTone } from '@/components/ui/StatusText';
import type { CloudLabAutoscalingMember, CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

import { number } from '../shared';

interface PoolState {
  tone: StatusTone;
  state: string;
  /** Why it does not grow; without one, the servers it holds are said. */
  why?: string;
}

const ADDING: PoolState = { tone: 'info', state: 'Adding a server' };
const REMOVING: PoolState = { tone: 'info', state: 'Removing a server' };

/** What the controller says it is doing, by the action of its last decision. */
const DOING: Record<string, PoolState> = {
  acquire_in_progress: ADDING,
  scale_up_minimum: ADDING,
  scale_up_pressure: ADDING,
  retire_in_progress: REMOVING,
  scale_down_idle: REMOVING,
  release_short_of_storage: REMOVING,
};

/** Turns wait, and the pool grows once this has passed. */
const WAITING: Record<string, string> = {
  cooldown: 'In its cooldown',
  cooldown_after_failure: 'Last server failed',
  not_sustained: 'To add a server',
  server_settling: 'For a server’s slots',
};

/** Servers are wanted, and the pool cannot add one. */
const HELD: Record<string, string> = {
  no_server_admits: 'No server is ready',
  server_short_of_storage: 'A server lacks room',
  slots_unconfirmed: 'Slots not confirmed',
};

const text = (value: unknown) => (typeof value === 'string' ? value : '');

/** Until an administrator does something. */
function stoppedBy(code: string, decision: Record<string, unknown>): string {
  if (code === 'placement_pinned') return 'One server is chosen';
  if (code === 'failed_servers') {
    const failed = decision.failed_servers as { count?: number } | undefined;
    return failed?.count ? `${failed.count} servers failed` : 'Its servers failed';
  }
  if (/^(acquire|retire)_/.test(code)) return 'Needs a decision';
  return 'Last step refused';
}

function heldBy(code: string, most: number): PoolState {
  if (code in WAITING) return { tone: 'info', state: 'Waiting', why: WAITING[code] };
  const why = code === 'at_maximum' ? `At its maximum of ${most}` : HELD[code];
  return { tone: 'warning', state: 'Cannot grow', why };
}

/** The most servers it may have. */
export const mostOf = ({ policy }: CloudLabAutoscalingSnapshot) =>
  Math.max(policy.min_hosts, policy.max_hosts);

export function poolState(pool: CloudLabAutoscalingSnapshot): PoolState {
  const { policy, runtime } = pool;
  if (!policy.enabled) return { tone: 'neutral', state: 'Off' };
  const { blocker_code: blocker, last_decision: decision } = runtime;
  if (blocker) return { tone: 'error', state: 'Stopped', why: stoppedBy(blocker, decision) };
  const { action, code } = decision;
  if (action === 'hold') return heldBy(text(code), mostOf(pool));
  // Right after it is turned on, the last decision is still from when it was off.
  return DOING[text(action)] ?? { tone: 'success', state: 'On' };
}

/** The controller's own sentence about it. */
export function poolReason({ policy, runtime }: CloudLabAutoscalingSnapshot): string | undefined {
  if (!policy.enabled) return undefined;
  return runtime.blocker_message || text(runtime.last_decision.message) || undefined;
}

const DECIDED: Record<string, string> = {
  disabled: 'Nothing, it is off',
  steady: 'No change',
  hold: 'No new server yet',
  blocked: 'No new server',
  acquire_in_progress: 'Wait for the new server',
  retire_in_progress: 'Wait until the server is gone',
  scale_up_minimum: 'Add a server to reach the minimum',
  scale_up_pressure: 'Add a server for the waiting turns',
  scale_down_idle: 'Remove an idle server',
  release_short_of_storage: 'Remove a server that lacks room',
};

/** What the controller last decided. The reason is {@link poolReason}. */
export function lastDecision({ runtime }: CloudLabAutoscalingSnapshot): string {
  const action = text(runtime.last_decision.action);
  return action ? (DECIDED[action] ?? action.replaceAll('_', ' ')) : 'None yet';
}

/** The new servers that failed one after another, which the pool counts until one is ready. */
interface FailedServers {
  count: number;
  /** Those for which the provider had no node, which do not stop the pool. */
  unplaced: number;
  reason: string;
  failed_at: string | null;
}

export function failedServers({ runtime }: CloudLabAutoscalingSnapshot): FailedServers {
  const kept = (runtime.last_decision.failed_servers ?? {}) as Partial<FailedServers>;
  const { count = 0, unplaced = 0, reason = '', failed_at = null } = kept;
  return { count, unplaced, reason, failed_at };
}

type SlotStatus = CloudLabAutoscalingSnapshot['runtime']['slot_status'][number];

/** A server of the pool, and what the controller says of its turns. */
export interface PoolServer {
  member: CloudLabAutoscalingMember;
  slots: SlotStatus | undefined;
}

export const poolServers = ({ members, runtime }: CloudLabAutoscalingSnapshot): PoolServer[] =>
  members.map((member) => ({
    member,
    slots: runtime.slot_status.find((status) => status.allocation_id === member.allocation_id),
  }));

const MEMBERS: Record<string, { tone: StatusTone; state: string }> = {
  active: { tone: 'success', state: 'Ready' },
  provisioning: { tone: 'info', state: 'Being added' },
  retiring: { tone: 'info', state: 'Being removed' },
  blocked: { tone: 'error', state: 'Blocked' },
  released: { tone: 'neutral', state: 'Removed' },
};

/** An active server that is not ready to take turns, by its readiness. */
const UNREADY: Record<string, { tone: StatusTone; state: string }> = {
  settling: { tone: 'info', state: 'Not ready yet' },
  unsized: { tone: 'warning', state: 'Without a limit' },
  silent: { tone: 'error', state: 'Not reporting' },
};

export function memberState({ member, slots }: PoolServer): { tone: StatusTone; state: string } {
  if (member.given_up && member.state !== 'released') return { tone: 'error', state: 'Given up' };
  const unready = member.state === 'active' ? UNREADY[slots?.readiness ?? ''] : undefined;
  return unready ?? MEMBERS[member.state] ?? { tone: 'neutral', state: member.state };
}

/** "3 ready, 1 being added": the servers it has, by their state. */
export function serversByState(servers: PoolServer[]): string {
  const counts = new Map<string, number>();
  for (const server of servers) {
    if (server.member.state === 'released') continue;
    const state = memberState(server).state.toLowerCase();
    counts.set(state, (counts.get(state) ?? 0) + 1);
  }
  if (counts.size === 0) return 'None';
  return [...counts].map(([state, count]) => `${number(count)} ${state}`).join(', ');
}

const atOnce = (turns: number) => `${number(turns)} ${turns === 1 ? 'turn' : 'turns'} at once`;

/** The turns it may run at once, once it has a limit or is asked for one. */
export function memberTurns({ member, slots }: PoolServer): string | null {
  const applied = slots?.applied_slots ?? member.slots_total;
  const wanted = slots?.desired_slots ?? member.slots_desired;
  if (applied === null) return wanted === null ? null : `${atOnce(wanted)}, not applied`;
  if (wanted === null || wanted === applied) return atOnce(applied);
  return `${atOnce(applied)}, changing to ${number(wanted)}`;
}

/** Why the controller could not set a server's limit. */
const UNSET: Record<string, string> = {
  host_not_ready: 'its host is not ready',
  host_launch_error: 'its host cannot start turns',
  host_heartbeat_stale: 'its host stopped reporting',
  capacity_missing: 'its host has not reported its size',
  capacity_incomplete: 'its host has not reported its whole size',
  capacity_stale: 'the last report of its host is old',
  capacity_below_minimum: 'it is too small for two turns',
  autoscaling_inactive: 'auto-scaling is off or stopped',
  awaiting_host_apply: 'its host has not applied it yet',
  autoscaling_slot_fence_refused: 'the change was refused',
};

const SILENT =
  'It stopped reporting and no longer counts as a working server, but it still takes a place under the maximum. Restart it. If its machine is gone, delete what is left at the provider, then choose Remove server on its page and tick that it is gone.';

/** Why a server that should take turns has no confirmed limit, or no longer counts. */
function limitNote({ member, slots }: PoolServer): string | null {
  if (member.state !== 'active' || !slots?.blocker_code) return null;
  if (slots.readiness === 'silent') return SILENT;
  return `Its limit is not confirmed: ${UNSET[slots.blocker_code] ?? slots.blocker_code}.`;
}

/** What keeps a server of the pool from work, why it was given up, and its last operation. */
export function memberNotes(server: PoolServer): string[] {
  const { member } = server;
  const failed = member.given_up || member.state === 'blocked';
  const notes = [
    limitNote(server),
    failed ? member.latest_acquire_failure || member.latest_acquire_message : null,
    member.latest_operation_message,
  ];
  return [...new Set(notes.filter((note): note is string => Boolean(note)))];
}
