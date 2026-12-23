import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { Fact, Facts } from '@/components/ui/Facts';

import { Notice } from '../console';
import { Time } from '../shared';

import { deletedRemains } from './sandboxConfirmations';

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
  deletionComplete,
}: {
  sandbox: AdminSandbox;
  observedAt: string;
  deletionComplete: boolean;
}) {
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
      {sandbox.state === 'stopped' && <Notice>The host reports this sandbox as stopped.</Notice>}
      {sandbox.state === 'cold' && (
        <Notice>
          Its host was removed. Only the latest checkpoint holds this sandbox; the next message to
          any of its chats restores it on another host.
        </Notice>
      )}
      {sandbox.state === 'restoring' && (
        <Notice warning>{sandbox.host} is recreating this sandbox from its checkpoint.</Notice>
      )}
      {sandbox.archived_at && (
        <Notice>
          Removed from the admin inventory.{' '}
          {deletionComplete
            ? deletedRemains(sandbox)
            : sandbox.state !== 'stopped'
              ? 'Any retained container and workspace files are unchanged. Chat history and recorded native state remain.'
              : 'Workspace files, native sessions, and chat history are retained.'}
        </Notice>
      )}
    </>
  );
}
