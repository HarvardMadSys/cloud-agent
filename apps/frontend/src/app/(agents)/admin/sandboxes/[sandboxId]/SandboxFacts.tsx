import Link from 'next/link';

import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import { conversationHref } from '@/lib/api/adminConversations';
import type { AdminSandboxHistory } from '@/lib/api/adminSandboxes';
import { LiveText } from '@/lib/liveClock';

import { AccountName } from '../../accountNames';
import { DETAIL_LINK, EMPTY_VALUE } from '../../console';
import { HostName, type useHostServers } from '../../serverNames';
import { agentName } from '../../agents/agentNames';
import { ago } from '../../shared';
import { Time, TimeWithUtc } from '../../Time';
import { taskName } from '../../taskTitle';
import { WorkplaceFact } from '../../workplace';
import { serverNow } from '../liveReadings';
import { formatBytes, type SandboxObservation } from '../present';
import { Code, limitsSet } from './SandboxNow';

/** An execution profile's name in words, for those that have one; the others are named as set. */
const ISOLATION: Record<string, string> = {
  'untrusted-kata-v1': 'Virtual machine (Kata)',
  'trusted-v1': 'Container',
};

/** The owner's initial is 44px in both directions under a finger: up, down and to the left. */
const INITIAL_REACH =
  '[@media(pointer:coarse)]:[&>button:first-child]:-my-3 [@media(pointer:coarse)]:[&>button:first-child]:-ml-[18px] [@media(pointer:coarse)]:[&>button:first-child]:py-3 [@media(pointer:coarse)]:[&>button:first-child]:pl-[18px]';

/** What is under Now while there is a sandbox, and still known of one that was deleted. */
function LastFacts({ sandbox }: Pick<SandboxObservation, 'sandbox'>) {
  return (
    <>
      <Fact label="Limits set">{limitsSet(sandbox)}</Fact>
      <Fact label="Container name">
        <Code>{sandbox.container_name}</Code>
      </Fact>
      {sandbox.container_id ? (
        <Fact label="Container ID">
          <Code>{sandbox.container_id}</Code>
        </Fact>
      ) : null}
    </>
  );
}

/** What the sandbox is: its owner, where it runs, what it runs and when it was last used. */
export function SandboxFacts({
  observation,
  taskCount,
  checkpoint,
  servers,
}: {
  observation: SandboxObservation;
  taskCount: number;
  checkpoint: AdminSandboxHistory['latest_checkpoint'] | null;
  servers: ReturnType<typeof useHostServers>;
}) {
  const { sandbox } = observation;
  const profile = sandbox.execution_profile;
  return (
    <Section title="Facts">
      <Facts label="Sandbox facts" look="columns">
        <Fact label="Owner">
          <AccountName id={sandbox.user_id} stacked className={INITIAL_REACH} />
        </Fact>
        <Fact label="Server">
          <HostName
            host={sandbox.host}
            server={servers.get(sandbox.host)}
            className="text-accent"
          />
        </Fact>
        <Fact label="Repository">
          <WorkplaceFact of={sandbox} />
        </Fact>
        <Fact label="Agent">
          <span title={sandbox.runtime_id}>
            {[agentName(sandbox.runtime_id), sandbox.runtime_version].filter(Boolean).join(' ')}
          </span>
        </Fact>
        <Fact label="Tasks">
          <span className="tabular-nums">
            {sandbox.member_count} of {sandbox.resident_slot_capacity}
          </span>
          {taskCount > sandbox.member_count ? (
            <span className={EMPTY_VALUE}>, {taskCount} over time</span>
          ) : null}
        </Fact>
        <Fact label="First task">
          <Link href={conversationHref(sandbox.origin_thread_id)} className={DETAIL_LINK}>
            {taskName({ title: sandbox.title, id: sandbox.origin_thread_id })}
          </Link>
        </Fact>
        <Fact label="Isolation">
          <span title={profile}>{ISOLATION[profile] ?? profile}</span>
        </Fact>
        <Fact label="Created">
          <TimeWithUtc value={sandbox.created_at} />
        </Fact>
        <Fact label="Last active">
          <TimeWithUtc value={sandbox.last_activity_at} />
        </Fact>
        <Fact label="Stops when idle">
          {sandbox.idle_deadline ? (
            <Time value={sandbox.idle_deadline} />
          ) : (
            <span className={EMPTY_VALUE}>No time set</span>
          )}
        </Fact>
        <Fact label="Server last answered">
          <Time value={sandbox.host_last_heartbeat_at} fallback="Unknown">
            <LiveText
              read={() =>
                ago(sandbox.host_last_heartbeat_at, serverNow(observation, performance.now()))
              }
            />
          </Time>
        </Fact>
        <Fact label="Checkpoint">
          {checkpoint ? (
            <>
              {formatBytes(checkpoint.size_bytes)}, <TimeWithUtc value={checkpoint.captured_at} />
            </>
          ) : (
            <span className={EMPTY_VALUE}>None</span>
          )}
        </Fact>
        {sandbox.deletion_state === 'deleted' ? <LastFacts sandbox={sandbox} /> : null}
      </Facts>
    </Section>
  );
}
