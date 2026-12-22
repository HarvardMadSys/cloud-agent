import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { Status } from '../console';
import { deletionStatus } from './present';

const DELETION_NOTES = {
  pending: { label: 'Deletion pending', tone: 'warning' },
  failed: { label: 'Deletion failed', tone: 'bad' },
} as const;

/** A row's lifecycle. A finished deletion is shown in place of the lost state it leaves. */
export function SandboxStatus({ sandbox }: { sandbox: AdminSandbox }) {
  const deletion = deletionStatus(sandbox);
  const note = deletion === 'pending' || deletion === 'failed' ? DELETION_NOTES[deletion] : null;
  const executing = sandbox.active_attempt_count > 0;
  return (
    <>
      <Status tone={executing ? 'active' : 'off'}>
        {deletion === 'deleted'
          ? 'deleted'
          : sandbox.state !== 'running'
            ? sandbox.state.replaceAll('_', ' ')
            : executing
              ? 'Executing'
              : 'Retained'}
      </Status>
      {note && (
        <span className="block text-xs">
          <Status tone={note.tone}>{note.label}</Status>
        </span>
      )}
      {executing && (
        <span className="block text-xs tabular-nums text-muted">
          {sandbox.active_attempt_count} active{' '}
          {sandbox.active_attempt_count === 1 ? 'turn' : 'turns'}
        </span>
      )}
    </>
  );
}
