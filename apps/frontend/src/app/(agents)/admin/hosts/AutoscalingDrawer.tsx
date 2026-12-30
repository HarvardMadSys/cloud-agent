'use client';

import Link from 'next/link';
import { useRef, useState, type RefObject } from 'react';

import { clockTime } from '@/components/features/admin/dates';
import { About } from '@/components/ui/About';
import { buttonClass } from '@/components/ui/Button';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import { ShowMore } from '@/components/ui/ShowMore';
import { StatusText } from '@/components/ui/StatusText';
import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { LiveText, useLiveClock } from '@/lib/liveClock';

import { LIST_LINK } from '../console';
import { ReadNotice } from '../ReadNotice';
import type { PoolAnswer } from '../reads/servers';
import { serverHref } from '../serverName';
import { number, Time } from '../shared';
import type { PartRead } from '../useAdminRead';
import {
  failedServers,
  lastDecision,
  lastLookNow,
  memberNotes,
  memberState,
  memberTurns,
  mostOf,
  poolSays,
  poolServers,
  poolState,
  poolTokenAt,
  serversByState,
  stoppedByFailures,
  turnsTogether,
  type PoolServer,
} from './autoscalingWords';
import { AUTOSCALING_SETTINGS } from './ComputeCredentials';
import { TryAutoscalingAgain } from './TryAutoscalingAgain';
import { useAfterStop } from './useAfterStop';

/** How the controller sizes a server: `desired_slots_v1`. */
const TURNS_AT_ONCE =
  'What its servers run together now. One that is not ready, does not report or has no confirmed limit is not counted. Each runs 3 turns for every 8 logical cores, or 1 for every 4 GiB of memory after the first 8, whichever is fewer, and at most 128. One too small for 2 turns gets no limit.';

/** The read of the pool, and the two ways to a newer answer. */
export interface PoolRead extends PartRead<PoolAnswer> {
  /** Takes the answer of a change. */
  replace: (pool: PoolAnswer) => void;
  /** Reads again. */
  retry: () => void;
}

/**
 * What auto-scaling does and why, the servers it added, and what it gave up on. What it is set to
 * is in its settings.
 */
export function AutoscalingDrawer({
  read: { data: pool, error, replace, retry },
  names,
  returnFocus,
  onClose,
}: {
  read: PoolRead;
  /** The names of the servers, also of removed ones, by their id. */
  names: Map<string, string>;
  /** The button that opens it, also when the page's address did. */
  returnFocus?: RefObject<HTMLElement>;
  onClose: () => void;
}) {
  return (
    <Drawer
      title="Auto-scaling"
      description={
        pool && (
          <Time value={pool.runtime.observed_at} fallback="Not observed yet">
            Observed <LiveText read={() => lastLookNow(pool)} />
          </Time>
        )
      }
      footer={
        <Link href={AUTOSCALING_SETTINGS} className={buttonClass('secondary')}>
          Settings
        </Link>
      }
      returnFocus={returnFocus}
      onClose={onClose}
      lang="en"
    >
      <div className="flex flex-col gap-6">
        <ReadNotice error={error} stale={pool !== null} />
        {pool && <Pool pool={pool} names={names} onPool={replace} onAnswered={retry} />}
      </div>
    </Drawer>
  );
}

function Pool({
  pool,
  names,
  onPool,
  onAnswered,
}: {
  pool: CloudLabAutoscalingSnapshot;
  names: Map<string, string>;
  onPool: PoolRead['replace'];
  onAnswered: () => void;
}) {
  const { policy, runtime } = pool;
  const { tone, state } = poolState(pool);
  const { box, said, open, change } = useAfterStop(pool);
  const account = poolTokenAt(pool);
  const servers = poolServers(pool);
  const { pressure_since: since, last_decision_at: decided } = runtime;
  return (
    <>
      <div ref={box}>
        <p
          ref={said}
          tabIndex={-1}
          className="ui-focus-ring w-fit rounded-sm text-[15px] font-medium leading-6"
        >
          <StatusText tone={tone}>{state}</StatusText>
        </p>
        {poolSays(pool).map((reason) => (
          <p
            key={reason}
            className="mt-1 text-pretty text-sm leading-5 text-secondary [overflow-wrap:anywhere]"
          >
            {reason}
          </p>
        ))}
        {account && (
          <p className="mt-1 text-sm leading-5">
            <Link href={account} className={LIST_LINK}>
              Open the account
            </Link>
          </p>
        )}
        <TryAutoscalingAgain pool={pool} open={open} onPool={onPool} onAnswered={onAnswered} />
      </div>
      {change}
      <Facts look="drawer" label="Now">
        <Fact label="Servers">{serversByState(servers)}</Fact>
        <Fact label="Servers allowed">{`${number(policy.min_hosts)} to ${number(mostOf(pool))}`}</Fact>
        <Fact
          label={
            <span className="inline-flex items-center gap-1">
              Turns at once <About name="Turns at once">{TURNS_AT_ONCE}</About>
            </span>
          }
        >
          {number(turnsTogether(servers))}
        </Fact>
        <Fact label="Turns for a new server">
          {runtime.queue_pressure === 0 ? 'None' : `${number(runtime.queue_pressure)} waiting`}
          {since && (
            <>
              , since <Time value={since}>{clockTime(since)}</Time>
            </>
          )}
        </Fact>
        <Fact label="Last decision">
          {lastDecision(pool)}
          {decided && <Under value={decided} />}
        </Fact>
        <Fact label="Cooldown">
          <Cooldown until={runtime.cooldown_until} />
        </Fact>
        <Failures pool={pool} />
      </Facts>
      <Servers servers={servers} names={names} />
    </>
  );
}

/** The controller keeps the time after it has passed. */
function Cooldown({ until }: { until: string | null }) {
  const waits = useLiveClock(() => Date.parse(until ?? '') > Date.now());
  if (until === null || !waits) return <>None</>;
  return (
    <>
      Until <Time value={until}>{clockTime(until)}</Time>
    </>
  );
}

/** A time on a line of its own under a value. */
function Under({ value }: { value: string }) {
  return (
    <span className="block text-xs leading-5 text-muted">
      <Time value={value}>{clockTime(value)}</Time>
    </span>
  );
}

/** What the pool counts of the new servers that failed, until one is ready. */
function Failures({ pool }: { pool: CloudLabAutoscalingSnapshot }) {
  const { count, unplaced, reason, failed_at: at } = failedServers(pool);
  // Once they have stopped the pool, its own sentence says why the last one failed.
  const said = stoppedByFailures(pool);
  return (
    <>
      {count > 0 && (
        <Fact label="Failed servers">
          {`${number(count)} in a row`}
          {reason && !said && <span className="block text-secondary">{reason}</span>}
          {at && <Under value={at} />}
        </Fact>
      )}
      {unplaced > 0 && <Fact label="No node placed">{`${number(unplaced)} in a row`}</Fact>}
    </>
  );
}

function Servers({ servers, names }: { servers: PoolServer[]; names: Map<string, string> }) {
  const [all, setAll] = useState(false);
  const list = useRef<HTMLUListElement>(null);
  const removed = servers.filter(({ member }) => member.state === 'released');
  const shown = [
    ...servers.filter(({ member }) => member.state !== 'released'),
    ...(all ? removed : []),
  ];
  if (servers.length === 0) return null;
  return (
    <Section title="Servers it added" level={3}>
      <ul ref={list}>
        {shown.map((server) => (
          <Server key={server.member.allocation_id} server={server} names={names} />
        ))}
      </ul>
      {removed.length > 0 && !all && (
        <ShowMore look="button" list={list} className="mt-3" onClick={() => setAll(true)}>
          Show {number(removed.length)} removed
        </ShowMore>
      )}
    </Section>
  );
}

function Server({ server, names }: { server: PoolServer; names: Map<string, string> }) {
  const { allocation_id: id, deployment_profile: setup, host, state, moving_out } = server.member;
  const { tone, state: words } = memberState(server);
  return (
    <li className="border-b border-border/60 py-2.5 text-sm leading-5">
      <div className="flex items-start justify-between gap-4">
        <Link
          href={serverHref(id)}
          className="ui-focus-ring relative min-w-0 rounded-sm font-medium underline-offset-2 [overflow-wrap:anywhere] hover:text-accent hover:underline [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:-inset-y-3 [@media(pointer:coarse)]:after:content-['']"
        >
          {names.get(id) ?? host ?? id}
        </Link>
        <StatusText tone={tone} className="shrink-0">
          {moving_out ? `${words}, moving out` : words}
        </StatusText>
      </div>
      <p className="mt-0.5 text-xs text-muted [overflow-wrap:anywhere]">
        {[setup, state !== 'released' && memberTurns(server)].filter(Boolean).join(' · ')}
      </p>
      {memberNotes(server).map((note) => (
        <p key={note} className="mt-0.5 text-xs text-secondary [overflow-wrap:anywhere]">
          {note}
        </p>
      ))}
    </li>
  );
}
