'use client';

import { useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { StatStrip } from '@/components/ui/StatStrip';
import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation } from '@/lib/api/compute';

import { useAdminView, type AdminView } from '../adminKept';
import { Figure, serversOnline, turnsNow } from '../Figure';
import { RUNNING_HREF, SANDBOXES_HREF } from '../overview/present';
import { overviewSummary } from '../reads/overview';
import { sandboxCount } from '../reads/sandboxes';
import { autoScaling } from '../reads/servers';
import { asksForAutoscaling, SERVERS_HREF } from '../serverName';
import { number } from '../shared';
import { usePartRead, type PartRead } from '../useAdminRead';
import { useReadPoll } from '../useReadPoll';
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

/** A read that is sent again as often as the hosts are read. */
function useFigure<T>(view: AdminView<T>, onDenied: () => void) {
  const read = usePartRead(view, 0, onDenied);
  useReadPoll(read, POOL_REFRESH_MS, { everyReturn: true });
  return read;
}

/** All servers together, over the list of them: what no card or row of the list says. */
export function ServersFigures({
  servers,
  hosts,
  allocations,
  onDenied,
}: {
  /** The servers that the list under the figures shows. */
  servers: PartRead<ServerSummary[]>;
  /** Null until the pool is read, and once it cannot be read again. */
  hosts: AgentRunnerHost[] | null;
  /** The managed servers, with the removed ones. */
  allocations: ComputeAllocation[];
  onDenied: () => void;
}) {
  const asked = asksForAutoscaling(useSearchParams());
  const [open, setOpen] = useState(asked);
  const close = () => {
    setOpen(false);
    // A reload after that does not open it again.
    if (asked) window.history.replaceState(null, '', SERVERS_HREF);
  };
  const overview = useFigure(useAdminView(overviewSummary), onDenied);
  const running = useFigure(useAdminView(sandboxCount, 'running', false), onDenied);
  const stopped = useFigure(useAdminView(sandboxCount, 'stopped', false), onDenied);
  const pool = useFigure(useAdminView(autoScaling), onDenied);
  const both = running.data &&
    stopped.data && { running: running.data.count, stopped: stopped.data.count };
  return (
    <>
      <StatStrip label="All servers">
        <Figure label="Online" read={current(servers)}>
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
          onClose={close}
        />
      )}
    </>
  );
}
