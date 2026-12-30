// Auto-scaling in words: what its figure over the list of servers and the drawer behind it say.
import type { StatusTone } from '@/components/ui/StatusText';
import type { CloudLabAutoscalingMember, CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { monotonicNow } from '@/lib/monotonicNow';

import type { PoolAnswer } from '../reads/servers';
import { editAccountHref } from '../settings/servers/addresses';
import { ago, number } from '../shared';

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

const NEEDS_DECISION = 'Needs a decision';
/** The token of its account was entered for another address of the provider. */
const ACCOUNT_NEEDS_TOKEN = 'account_needs_token';

/**
 * A step that the control plane refused when the controller took it, by its code: in short, and in
 * a sentence. The controller looks again as usual, and takes the step again if it is still due.
 * `tests/unit/test_web_words.py` compares these codes and those of `UNSET` with the service's.
 */
export const REFUSED: Record<string, [string, string]> = {
  action_refused: ['Last step refused', 'Its last step was refused without a reason.'],
  autoscaling_acquire_blocked: [
    NEEDS_DECISION,
    'It cannot add a server until you decide about the one whose adding has stopped.',
  ],
  autoscaling_at_capacity: [
    'At its maximum',
    'It cannot add a server: it has the most it may have. One that failed or is being removed counts until it is gone.',
  ],
  autoscaling_connection_unverified: [
    'Account not verified',
    'It cannot add or remove a server: the server’s cloud account, or the SSH key of all servers, is not verified or needs its token again. Look at both in the settings.',
  ],
  autoscaling_disabled: ['It was turned off', 'It was turned off before it could add a server.'],
  autoscaling_member_not_found: [
    'Server is gone',
    'It cannot remove the idle server that it chose: that one is no longer its own.',
  ],
  autoscaling_member_not_idle: [
    'Server is in use',
    'It cannot remove the server that it chose: turns run on it, or it has sandboxes.',
  ],
  autoscaling_member_not_retirable: [
    'Server is not ready',
    'It cannot remove the server that it chose: that one is not ready, or is being removed already.',
  ],
  autoscaling_minimum_capacity: [
    'At its minimum',
    'It cannot remove a server: it has the fewest it may have.',
  ],
  autoscaling_operation_in_flight: [
    'Waits for a server',
    'It cannot add or remove a server while another one is being added or removed.',
  ],
  autoscaling_placement_pinned: [
    'One server is chosen',
    'It cannot add or remove a server while new sandboxes start on one chosen server. Let them start on any server.',
  ],
  autoscaling_profile_unavailable: [
    'No free server setup',
    'It cannot add a server: each of its server setups has one. Add a setup in the settings, or remove a server.',
  ],
  autoscaling_scale_down_disabled: [
    'May not remove one',
    'It cannot remove a server: that is turned off in the settings.',
  ],
  idempotency_conflict: [
    'Asked for twice',
    'It had asked for another step at the same time, so this one was refused.',
  ],
};

/** What an administrator has to act on first, or null if its own last step was refused. */
function stoppedBy(code: string, decision: Record<string, unknown>): string | null {
  if (code === 'placement_pinned') return 'One server is chosen';
  if (code === ACCOUNT_NEEDS_TOKEN) return 'Account needs token';
  if (code === 'failed_servers') {
    const failed = decision.failed_servers as { count?: number } | undefined;
    return failed?.count ? `${failed.count} servers failed` : 'Its servers failed';
  }
  return /^(acquire|retire)_/.test(code) ? NEEDS_DECISION : null;
}

/** Why it is stopped until an administrator acts, in a few words; null if it is not. */
export const waitsFor = ({ policy, runtime }: CloudLabAutoscalingSnapshot): string | null =>
  policy.enabled && runtime.blocker_code
    ? stoppedBy(runtime.blocker_code, runtime.last_decision)
    : null;

function heldBy(code: string, most: number): PoolState {
  if (code in WAITING) return { tone: 'info', state: 'Waiting', why: WAITING[code] };
  const why = code === 'at_maximum' ? `At its maximum of ${most}` : HELD[code];
  return { tone: 'warning', state: 'Cannot grow', why };
}

/** The most servers it may have. */
export const mostOf = ({ policy }: CloudLabAutoscalingSnapshot) =>
  Math.max(policy.min_hosts, policy.max_hosts);

/**
 * The controller looks at the servers every 5 minutes at most. After this long without a look the
 * control plane takes it to have been away too (`_WATCH_GAP`).
 */
const WATCH_GAP_MS = 10 * 60_000;

/**
 * Whether the controller still looked when the pool was read. Both times are the server's, since
 * the browser's clock may be wrong. One that has never looked has left no time.
 */
export const looks = ({ runtime, observed_at: read }: CloudLabAutoscalingSnapshot) =>
  Date.parse(read) - Date.parse(runtime.observed_at ?? '') <= WATCH_GAP_MS;

/** How long ago it last looked, `later` milliseconds after the pool was read. */
const lastLook = ({ runtime, observed_at: read }: CloudLabAutoscalingSnapshot, later = 0) =>
  ago(runtime.observed_at, Date.parse(read) + later);

/** The same as time passes. */
export const lastLookNow = (pool: PoolAnswer) => lastLook(pool, monotonicNow() - pool.readAtMs);

export function poolState(pool: CloudLabAutoscalingSnapshot): PoolState {
  const { policy, runtime } = pool;
  if (!policy.enabled) return { tone: 'neutral', state: 'Off' };
  const { observed_at: observed, blocker_code: blocker, last_decision: decision } = runtime;
  if (!looks(pool)) {
    const why = observed ? `Last looked ${lastLook(pool)}` : 'Has not looked yet';
    return { tone: 'error', state: 'Not working', why };
  }
  if (blocker) {
    const wanted = waitsFor(pool);
    if (wanted) return { tone: 'warning', state: 'Stopped', why: wanted };
    return { tone: 'error', state: 'Stopped', why: REFUSED[blocker]?.[0] ?? 'Last step refused' };
  }
  const { action, code } = decision;
  if (action === 'hold') return heldBy(text(code), mostOf(pool));
  // Right after it is turned on, the last decision is still from when it was off.
  return DOING[text(action)] ?? { tone: 'success', state: 'On' };
}

/** The name of its account, if it waits for the token of that. */
export const needsTokenOf = ({ policy, runtime }: CloudLabAutoscalingSnapshot): string =>
  policy.enabled && runtime.blocker_code === ACCOUNT_NEEDS_TOKEN
    ? text(runtime.last_decision.account)
    : '';

/** Where to enter the token that it waits for, if that is why it is stopped. */
export const poolTokenAt = ({ policy, runtime }: CloudLabAutoscalingSnapshot): string | null =>
  policy.enabled && runtime.blocker_code === ACCOUNT_NEEDS_TOKEN
    ? editAccountHref(policy.connection_id)
    : null;

/** The controller's own sentence. For a refused step it has a general one, and a code. */
function controllerReason({ runtime }: CloudLabAutoscalingSnapshot): string {
  const { blocker_code: code, blocker_message: message, last_decision: decision } = runtime;
  if (code && stoppedBy(code, decision) === null)
    return REFUSED[code]?.[1] ?? `${message ?? 'Its last step was refused.'} (${code})`;
  return message || text(decision.message);
}

/** Why it is in its state, in whole sentences. */
export function poolReasons(pool: CloudLabAutoscalingSnapshot): string[] {
  if (!pool.policy.enabled) return [];
  const away = pool.runtime.observed_at
    ? 'The controller should look at the servers at least every 5 minutes. It has stopped, or fails each time. The rest here is from its last look.'
    : 'The controller should look at the servers at least every 5 minutes, and has not done so yet.';
  return [looks(pool) ? '' : away, controllerReason(pool)].filter(Boolean);
}

/** What there is to say beside its state. */
export function poolSays(pool: CloudLabAutoscalingSnapshot): string[] {
  const reasons = poolReasons(pool);
  const { why } = poolState(pool);
  return reasons.length || !why ? reasons : [why];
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

/** What the controller last decided. The reason is among {@link poolReasons}. */
export function lastDecision({ runtime }: CloudLabAutoscalingSnapshot): string {
  const { blocker_code: blocker, last_decision: decision } = runtime;
  if (blocker && stoppedBy(blocker, decision) === null) return 'Refused';
  const action = text(decision.action);
  return action ? (DECIDED[action] ?? action.replaceAll('_', ' ')) : 'None yet';
}

/** Whether it adds no more servers since too many failed, until an administrator says so. */
export const stoppedByFailures = ({ policy, runtime }: CloudLabAutoscalingSnapshot) =>
  policy.enabled && runtime.blocker_code === 'failed_servers';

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

/** While one server is chosen for new sandboxes, no limit is checked, and the last ones hold. */
const UNCHECKED = 'autoscaling_inactive';

/**
 * The turns that its servers run together now. A server takes none before it is ready, nor while
 * its limit is not confirmed.
 */
export function turnsTogether(servers: PoolServer[]): number {
  return servers
    .filter(
      ({ member, slots }) =>
        member.state === 'active' && (!slots?.blocker_code || slots.blocker_code === UNCHECKED),
    )
    .reduce((sum, { slots }) => sum + (slots?.applied_slots ?? 0), 0);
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

const HOST_NOT_READY = 'its host is not ready';
const REPORT_OLD = 'the last report of its host is old';

/** Why the controller could not set a server's limit. */
export const UNSET: Record<string, string> = {
  host_not_ready: HOST_NOT_READY,
  autoscaling_host_not_ready: HOST_NOT_READY,
  host_launch_error: 'its host cannot start turns',
  host_heartbeat_stale: 'its host stopped reporting',
  capacity_missing: 'its host has not reported its size',
  capacity_incomplete: 'its host has not reported its whole size',
  capacity_stale: REPORT_OLD,
  autoscaling_capacity_stale: REPORT_OLD,
  capacity_below_minimum: 'it is too small for two turns',
  awaiting_host_apply: 'its host has not applied it yet',
  autoscaling_member_not_ready: 'it is not ready yet',
  autoscaling_member_not_live: 'it is being removed',
  autoscaling_placement_pinned: 'one server was chosen for new sandboxes meanwhile',
  autoscaling_host_binding_changed: 'its host changed meanwhile',
  autoscaling_capacity_changed: 'its host reported another size meanwhile',
  autoscaling_revision_conflict: 'the settings of auto-scaling changed meanwhile',
  autoscaling_runtime_conflict: 'the controller looked twice at the same time',
  autoscaling_slot_fence_refused: 'the change was refused',
};

const SILENT =
  'It stopped reporting and no longer counts as a working server, but it still takes a place under the maximum. Restart it. If its machine is gone, delete what is left at the provider, then choose Remove server on its page and tick that it is gone.';

/** Why a server has no confirmed limit, or no longer counts. */
function limitNote({ slots }: PoolServer): string | null {
  if (!slots?.blocker_code) return null;
  if (slots.readiness === 'silent') return SILENT;
  if (slots.blocker_code === UNCHECKED)
    return 'Its limit is not checked while new sandboxes go to one chosen server.';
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
