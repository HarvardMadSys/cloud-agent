import type { AdminSandbox, AdminSandboxTrajectory } from '@/lib/api/adminSandboxes';
import { Fact, Facts } from '@/components/ui/Facts';

import { AccountName } from '../../accountNames';
import { EMPTY_VALUE } from '../../console';
import { HostName, type useServerNames } from '../../serverNames';
import { TimeWithUtc } from '../../shared';
import { WorkplaceFact } from '../../workplace';
import { formatBytes } from '../present';

/** What the sandbox is: its owner, where it runs, what it runs and when it was last used. */
export function SandboxFacts({
  sandbox,
  memberCount,
  checkpoint,
  servers,
}: {
  sandbox: AdminSandbox;
  memberCount: number;
  checkpoint: AdminSandboxTrajectory['latest_checkpoint'] | null;
  servers: ReturnType<typeof useServerNames>;
}) {
  return (
    <Facts label="Sandbox facts" look="columns">
      <Fact label="Owner">
        <AccountName id={sandbox.user_id} />
      </Fact>
      <Fact label="Repository">
        <WorkplaceFact of={sandbox} />
      </Fact>
      <Fact label="Host">
        <HostName host={sandbox.host} server={servers.get(sandbox.host)} />
      </Fact>
      <Fact label="Runtime">
        {sandbox.runtime_version
          ? `${sandbox.runtime_id} ${sandbox.runtime_version}`
          : sandbox.runtime_id}
      </Fact>
      <Fact label="Container">{sandbox.container_name}</Fact>
      <Fact label="Members">
        <span className="tabular-nums">{String(memberCount)}</span>
      </Fact>
      <Fact label="Created">
        <TimeWithUtc value={sandbox.created_at} />
      </Fact>
      <Fact label="Last activity">
        <TimeWithUtc value={sandbox.last_activity_at} />
      </Fact>
      <Fact label="Latest checkpoint">
        {checkpoint ? (
          <>
            {formatBytes(checkpoint.size_bytes)}, <TimeWithUtc value={checkpoint.captured_at} />
          </>
        ) : (
          <span className={EMPTY_VALUE}>None</span>
        )}
      </Fact>
    </Facts>
  );
}
