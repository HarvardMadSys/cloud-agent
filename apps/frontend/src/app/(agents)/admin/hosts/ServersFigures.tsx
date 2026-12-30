'use client';

import { useRef, useState } from 'react';

import { StatStrip } from '@/components/ui/StatStrip';
import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation } from '@/lib/api/compute';

import { useAdminView } from '../adminKept';
import { Figure, serversOnline, turnsNow } from '../Figure';
import { RUNNING_HREF, SANDBOXES_HREF } from '../overview/present';
import { overviewSummary } from '../reads/overview';
import { sandboxCount } from '../reads/sandboxes';
import { autoScaling } from '../reads/servers';
import { number } from '../shared';
import type { PartRead } from '../useAdminRead';
import { current, useFigure } from '../useFigure';
import { AutoscalingDrawer } from './AutoscalingDrawer';
import { autoscalingFigure } from './autoscalingFigure';
import { turnsAtOnce } from './serverLoad';
import type { ServerSummary } from './serverStatus';
import { POOL_REFRESH_MS } from './useRunnerPool';

/** All servers together, over the list of them: what no card or row of the list says. */
export function ServersFigures({
  servers,
  hosts,
  allocations,
  showPool = false,
  onPoolClosed,
  onDenied,
}: {
  /** The servers that the list under the figures shows. */
  servers: PartRead<ServerSummary[]>;
  /** Null until the pool is read, and once it cannot be read again. */
  hosts: AgentRunnerHost[] | null;
  /** The managed servers, with the removed ones. */
  allocations: ComputeAllocation[];
  /** Opens with what auto-scaling does, as from the Overview. */
  showPool?: boolean;
  onPoolClosed?: () => void;
  onDenied: () => void;
}) {
  const [open, setOpen] = useState(showPool);
  const poolButton = useRef<HTMLButtonElement>(null);
  const overview = useFigure(useAdminView(overviewSummary), POOL_REFRESH_MS, onDenied);
  const running = useFigure(
    useAdminView(sandboxCount, 'running', false),
    POOL_REFRESH_MS,
    onDenied,
  );
  const stopped = useFigure(
    useAdminView(sandboxCount, 'stopped', false),
    POOL_REFRESH_MS,
    onDenied,
  );
  const pool = useFigure(useAdminView(autoScaling), POOL_REFRESH_MS, onDenied);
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
        <Figure
          label="Auto-scaling"
          onOpen={() => setOpen(true)}
          opener={poolButton}
          read={current(pool)}
        >
          {autoscalingFigure}
        </Figure>
      </StatStrip>
      {open && (
        <AutoscalingDrawer
          read={pool}
          names={new Map(allocations.map(({ id, name }) => [id, name]))}
          returnFocus={poolButton}
          onClose={() => {
            setOpen(false);
            onPoolClosed?.();
          }}
        />
      )}
    </>
  );
}
