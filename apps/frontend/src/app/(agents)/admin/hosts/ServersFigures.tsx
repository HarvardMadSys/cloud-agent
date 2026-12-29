'use client';

import { useState } from 'react';

import { StatStrip } from '@/components/ui/StatStrip';
import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation } from '@/lib/api/compute';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { Figure, serversOnline, turnsNow } from '../Figure';
import { RUNNING_HREF, SANDBOXES_HREF } from '../overview/present';
import { overviewSummary } from '../reads/overview';
import { sandboxCount } from '../reads/sandboxes';
import { autoScaling } from '../reads/servers';
import { number } from '../shared';
import { usePartRead, type PartRead } from '../useAdminRead';
import { AutoscalingDrawer } from './AutoscalingDrawer';
import { autoscalingFigure } from './autoscalingFigure';
import { turnsAtOnce } from './serverLoad';
import type { ServerSummary } from './serverStatus';
import { POOL_REFRESH_MS } from './useRunnerPool';

/** Nothing here says when a figure was read, so one that cannot be read again is not shown. */
const current = <T,>({ data, error }: PartRead<T>): PartRead<T> => ({
  data: error === null ? data : null,
  error,
});

/**
 * All servers together, over the list of them: what no card or row of the list says. The figures
 * are read again as often as the hosts are.
 */
export function ServersFigures({
  servers,
  hosts,
  allocations,
  onDenied,
}: {
  /** The servers that the list under the figures shows. */
  servers: PartRead<ServerSummary[]>;
  /** Null until the pool is read. */
  hosts: AgentRunnerHost[] | null;
  /** The managed servers, with the removed ones. */
  allocations: ComputeAllocation[];
  onDenied: () => void;
}) {
  const [refreshKey, setRefreshKey] = useState(0);
  const [open, setOpen] = useState(false);
  usePoll(() => setRefreshKey((value) => value + 1), POOL_REFRESH_MS, { everyReturn: true });
  const overview = usePartRead(useAdminView(overviewSummary), refreshKey, onDenied);
  const running = usePartRead(useAdminView(sandboxCount, 'running', false), refreshKey, onDenied);
  const stopped = usePartRead(useAdminView(sandboxCount, 'stopped', false), refreshKey, onDenied);
  const pool = usePartRead(useAdminView(autoScaling), refreshKey, onDenied);
  const both = running.data &&
    stopped.data && { running: running.data.count, stopped: stopped.data.count };
  return (
    <>
      <StatStrip label="All servers">
        <Figure label="Online" read={servers}>
          {serversOnline}
        </Figure>
        <Figure label="Turns running" href={RUNNING_HREF} read={current(overview)}>
          {({ turns }) => turnsNow(turns, hosts && turnsAtOnce(hosts))}
        </Figure>
        <Figure
          label="Sandboxes"
          href={SANDBOXES_HREF}
          read={current({ data: both, error: running.error ?? stopped.error })}
        >
          {(count) => ({
            value: number(count.running),
            note: count.stopped === 0 ? 'None stopped' : `${number(count.stopped)} stopped`,
          })}
        </Figure>
        <Figure label="Auto-scaling" onOpen={() => setOpen(true)} read={current(pool)}>
          {autoscalingFigure}
        </Figure>
      </StatStrip>
      {open && (
        <AutoscalingDrawer
          read={pool}
          names={new Map(allocations.map(({ id, name }) => [id, name]))}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}
