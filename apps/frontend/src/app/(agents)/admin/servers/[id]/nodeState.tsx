'use client';

import type { AgentRunnerHost } from '@/lib/api/admin';
import { useLiveClock } from '@/lib/liveClock';

import { EmptyState } from '@/components/ui/EmptyState';
import { liveAgeSeconds } from '../../hosts/capacity';
import { isReporting } from '../../hosts/format';
import type { HostActions } from '../../hosts/useHostActions';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import { countOf, formatAge } from '../../shared';
import type { OneServer, ServerNode } from './oneServer';

// What a removal waits for. Unmovable sandboxes hold a moving one until it is removed again.
function removalProgress(host: AgentRunnerHost): string {
  const work = `${countOf(host.slots_used, 'turn or environment run', 'turns or environment runs')} left`;
  if (!host.removal_moves_out) return work;
  const progress = `Moving out: ${countOf(host.sandboxes_left ?? 0, 'sandbox', 'sandboxes')}, ${work}`;
  const unmovable = host.sandboxes_unmovable ?? 0;
  if (unmovable === 0) return progress;
  return host.removal_leaves_unmoved
    ? `${progress}; ${unmovable} cannot move and stay`
    : `${progress}; ${unmovable} cannot move, remove again to leave them`;
}

/** Counts up by itself, so that the page around it is not drawn again every second. */
function LastReported({ host, readAtMs }: { host: AgentRunnerHost; readAtMs: number }) {
  const age = useLiveClock((nowMs) =>
    formatAge(liveAgeSeconds(host.seconds_since_seen, nowMs - readAtMs)),
  );
  return <>Last reported {age}</>;
}

/** What follows from a host's status, beside it. Nothing for one that takes turns. */
export function NodeReason({ host, readAtMs }: { host: AgentRunnerHost; readAtMs: number }) {
  let reason;
  if (host.removal_pending) reason = removalProgress(host);
  else if (host.status === 'draining') reason = 'Takes no new turns';
  else if (host.status === 'offline') reason = <LastReported host={host} readAtMs={readAtMs} />;
  if (!reason) return null;
  return <span className="text-secondary">{reason}</span>;
}

/**
 * The way back for a host that an administrator holds from new turns. A deployment that updates the
 * host puts it back to work itself.
 */
function wayBack(host: AgentRunnerHost): 'Resume' | 'Keep' | null {
  if (host.status !== 'draining' || host.drain_fence_active) return null;
  return host.removal_pending ? 'Keep' : 'Resume';
}

/**
 * Pause, or the way back from what holds the machine from new turns, if either can be done. A
 * machine may have several hosts at work, and pausing only one would leave it taking turns.
 */
export function pauseAction({ host, compatible }: ServerNode, actions: HostActions) {
  if (host.status === 'online')
    return {
      label: 'Pause',
      act: () => actions.pause(compatible.filter((item) => item.status === 'online')),
    };
  const back = wayBack(host);
  return (
    back && {
      label: back === 'Keep' ? 'Keep server' : back,
      act: () => actions.resume(compatible.filter((item) => wayBack(item) === back)),
    }
  );
}

export function PauseButton({
  node,
  busy,
  actions,
}: {
  node: ServerNode;
  busy: boolean;
  actions: HostActions;
}) {
  const pause = pauseAction(node, actions);
  if (!pause) return null;
  return (
    <button
      type="button"
      className="ui-button ui-button-secondary ui-button-held"
      aria-disabled={busy}
      onClick={pause.act}
    >
      {pause.label}
    </button>
  );
}

/** The hosts held from new turns on a machine whose own button does not bring them back. */
export function heldBeside({ host, compatible }: ServerNode) {
  return compatible.flatMap((item) => {
    const back = wayBack(item);
    return back === null || back === wayBack(host)
      ? []
      : [{ host: item, label: `${back} ${item.host}` }];
  });
}

/** Why a server has no load and no settings of its own to show. */
export function NoNode({ server, pool }: { server: OneServer; pool: RunnerPool }) {
  const own = pool.hosts.filter(({ host }) => server.hosts.includes(host));
  let why = 'No agent reports from this server.';
  if (pool.pool === null) why = 'What its agent reports could not be read.';
  else if (own.some(isReporting))
    why = 'Its agent reports, but it does not run sandboxes with Kata, so it takes no turns here.';
  return <EmptyState>{why}</EmptyState>;
}
