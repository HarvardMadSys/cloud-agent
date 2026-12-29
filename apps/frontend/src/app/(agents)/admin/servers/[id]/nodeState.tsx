'use client';

import type { AgentRunnerHost } from '@/lib/api/admin';
import { useLiveClock } from '@/lib/liveClock';

import { liveAgeSeconds } from '../../hosts/capacity';
import type { HostActions } from '../../hosts/useHostActions';
import { countOf, formatAge } from '../../shared';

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
 * Pause, or the way back from what holds the host from new turns. A deployment that updates the
 * host puts it back to work itself.
 */
export function PauseButton({
  host,
  busy,
  actions,
}: {
  host: AgentRunnerHost;
  busy: boolean;
  actions: HostActions;
}) {
  let button: { label: string; act: (host: string) => void } | null = null;
  if (host.status === 'online') button = { label: 'Pause', act: actions.pause };
  else if (host.status === 'draining' && !host.drain_fence_active)
    button = { label: host.removal_pending ? 'Keep server' : 'Resume', act: actions.resume };
  if (!button) return null;
  const { label, act } = button;
  return (
    <button
      type="button"
      className="ui-button ui-button-secondary ui-button-held"
      aria-disabled={busy}
      onClick={() => act(host.host)}
    >
      {label}
    </button>
  );
}
