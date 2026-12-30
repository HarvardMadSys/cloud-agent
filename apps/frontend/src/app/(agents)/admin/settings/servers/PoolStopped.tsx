'use client';

import { Callout } from '@/components/ui/Callout';
import { StatusText } from '@/components/ui/StatusText';
import { usePoll } from '@/lib/usePoll';

import { useAdminView } from '../../adminKept';
import { poolReasons, poolState } from '../../hosts/autoscalingWords';
import { TryAutoscalingAgain } from '../../hosts/TryAutoscalingAgain';
import { autoScaling } from '../../reads/servers';
import { useAdminRead } from '../../useAdminRead';

const POLL_MS = 30_000;

/** Why auto-scaling has stopped, while it has. The rest of what it does is on Servers. */
export function PoolStopped({
  revision,
  onDenied,
}: {
  /** Of its settings: a save may start it again. */
  revision: number;
  onDenied: () => void;
}) {
  const view = useAdminView(autoScaling);
  const { data: pool, replace, retry } = useAdminRead(view, revision, onDenied);
  usePoll(retry, POLL_MS);
  if (!pool) return null;
  const { tone, state } = poolState(pool);
  if (state !== 'Stopped' && state !== 'Not working') return null;
  return (
    <Callout role="status" tone={tone === 'error' ? 'error' : 'warning'} className="my-3 text-sm">
      <StatusText tone={tone} className="font-medium leading-6">
        {state}
      </StatusText>
      {poolReasons(pool).map((reason) => (
        <p key={reason} className="mt-1 text-pretty leading-5 [overflow-wrap:anywhere]">
          {reason}
        </p>
      ))}
      <TryAutoscalingAgain pool={pool} onPool={replace} onAnswered={retry} />
    </Callout>
  );
}
