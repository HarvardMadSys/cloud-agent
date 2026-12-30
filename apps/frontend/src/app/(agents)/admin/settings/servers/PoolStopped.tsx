'use client';

import Link from 'next/link';
import { useEffect, useRef } from 'react';

import { Callout } from '@/components/ui/Callout';
import { StatusText } from '@/components/ui/StatusText';

import { LIST_LINK } from '../../console';
import type { PoolRead } from '../../hosts/AutoscalingDrawer';
import { poolSays, poolState, poolTokenAt } from '../../hosts/autoscalingWords';
import { TryAutoscalingAgain } from '../../hosts/TryAutoscalingAgain';
import { useAfterTryAgain } from '../../hosts/useAfterTryAgain';
import { ReadNotice } from '../../ReadNotice';

/**
 * Why auto-scaling has stopped, while it has, or why nobody can tell. The rest of what it does is
 * on Servers.
 */
export function PoolStopped({
  read: { data: pool, error, replace, retry },
  revision,
}: {
  read: PoolRead;
  /** Of its settings: a save may start it again. */
  revision: number;
}) {
  const seen = useRef(revision);
  useEffect(() => {
    if (seen.current === revision) return;
    seen.current = revision;
    retry();
  }, [revision, retry]);
  const { tone, state } = pool ? poolState(pool) : { tone: 'neutral' as const, state: '' };
  const stopped = state === 'Stopped' || state === 'Not working';
  const account = pool && poolTokenAt(pool);
  const { box, said, room, onPool } = useAfterTryAgain(pool, replace);
  const words = pool && (
    <>
      <p ref={said} tabIndex={-1} className="ui-focus-ring w-fit rounded-sm font-medium leading-6">
        <StatusText tone={tone}>{state}</StatusText>
      </p>
      {poolSays(pool).map((reason) => (
        <p key={reason} className="mt-1 text-pretty leading-5 [overflow-wrap:anywhere]">
          {reason}
        </p>
      ))}
    </>
  );
  return (
    <>
      <ReadNotice
        error={error && `Could not read what auto-scaling does now: ${error}`}
        stale={stopped}
        onRetry={retry}
        className="py-3"
      />
      {pool && (stopped || room !== undefined) ? (
        <div ref={box} style={{ minHeight: room }} className="my-3 grid text-sm">
          {stopped ? (
            <Callout role="status" tone={tone === 'error' ? 'error' : 'warning'}>
              {words}
              {account && (
                <p className="mt-1 leading-5">
                  <Link href={account} className={LIST_LINK}>
                    Open the account
                  </Link>
                </p>
              )}
              <TryAutoscalingAgain pool={pool} onPool={onPool} onAnswered={retry} />
            </Callout>
          ) : (
            <div role="status" className="rounded-lg border border-border px-3 py-2">
              {words}
            </div>
          )}
        </div>
      ) : null}
    </>
  );
}
