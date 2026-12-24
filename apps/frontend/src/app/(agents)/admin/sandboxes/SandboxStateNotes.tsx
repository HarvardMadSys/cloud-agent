import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { Fact, Facts } from '@/components/ui/Facts';

import { Notice } from '../console';
import { Time } from '../shared';

import { isRecoverable } from './sandboxActions';

/** The dot beside the state: a turn in flight, a change under way, or neither. */
function stateTone(sandbox: AdminSandbox): StatusTone {
  if (sandbox.state === 'stopping' || sandbox.state === 'restoring') return 'warning';
  return sandbox.active_attempt_count > 0 ? 'info' : 'neutral';
}

/**
 * The sandbox's state when the details were read, what that state means, and
 * whether it is removed from the admin inventory.
 */
export function SandboxStateNotes({
  sandbox,
  observedAt,
}: {
  sandbox: AdminSandbox;
  observedAt: string;
}) {
  const failures = sandbox.restore_failures;
  return (
    <>
      <Facts label="Reviewed state" look="columns">
        <Fact label="State">
          <StatusText tone={stateTone(sandbox)}>{sandbox.state.replaceAll('_', ' ')}</StatusText>
        </Fact>
        <Fact label="Reviewed">
          <Time value={observedAt} />
        </Fact>
      </Facts>
      {sandbox.state === 'stopping' && (
        <Notice warning>
          {sandbox.stop_requested_at ? 'Stop requested.' : 'Container is stopping.'} Waiting for the
          host to confirm that the container has stopped.
        </Notice>
      )}
      {sandbox.state === 'cold' && failures > 0 && (
        <Notice warning>
          {failures === 1 ? '1 restore' : `${failures} restores`} from its checkpoint failed, the
          last on {sandbox.host}, whose log says why. A waiting message is tried again when a host
          can take it, on other hosts first.
        </Notice>
      )}
      {sandbox.state === 'cold' && failures === 0 && (
        <Notice>
          Its host was removed. The next message to any of its chats restores it from its latest
          checkpoint on another host.
        </Notice>
      )}
      {isRecoverable(sandbox) && (
        <Notice warning>
          Hosts reported its checkpoint as missing or damaged, so its chats cannot continue. If the
          checkpoint is in the archive bucket again, restore the sandbox from it.
        </Notice>
      )}
      {sandbox.state === 'restoring' && (
        <Notice warning>{sandbox.host} is recreating this sandbox from its checkpoint.</Notice>
      )}
      {sandbox.archived_at && <Notice>Removed from the admin inventory.</Notice>}
    </>
  );
}
