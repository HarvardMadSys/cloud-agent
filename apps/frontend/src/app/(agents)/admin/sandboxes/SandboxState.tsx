import { timeTitle } from '@/components/features/admin/dates';
import { RowLine } from '@/components/features/admin/list/ListTable';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { deletionStatus } from './present';

const STATES: Record<string, { label: string; tone?: StatusTone }> = {
  provisioning: { label: 'Provisioning' },
  starting: { label: 'Starting' },
  stopping: { label: 'Stopping', tone: 'warning' },
  stopped: { label: 'Stopped' },
  lost: { label: 'Lost', tone: 'error' },
  cold: { label: 'Checkpoint only' },
  restoring: { label: 'Restoring', tone: 'warning' },
};

/** A sandbox's state in the console's words. A finished deletion stands for the state it leaves. */
export function sandboxState(sandbox: AdminSandbox): {
  label: string;
  tone?: StatusTone | 'busy';
} {
  if (deletionStatus(sandbox) === 'deleted') return { label: 'Deleted' };
  if (sandbox.state !== 'running') return STATES[sandbox.state] ?? { label: sandbox.state };
  const turns = sandbox.active_attempt_count;
  if (turns > 0)
    return { label: turns === 1 ? 'Running a turn' : `Running ${turns} turns`, tone: 'info' };
  return sandbox.active_operation_count > 0 ? { label: 'In use', tone: 'busy' } : { label: 'Idle' };
}

const DELETION: Record<string, { label: string; ink: string }> = {
  pending: { label: 'Deletion pending', ink: '!text-status-warning' },
  failed: { label: 'Deletion failed', ink: '!text-status-error' },
};

/** How a sandbox stands, with what an administrator has to know about it under that. */
export function SandboxState({
  sandbox,
  removed = false,
}: {
  sandbox: AdminSandbox;
  /** Say that it was removed from the list, beside others that were not. */
  removed?: boolean;
}) {
  const { label, tone } = sandboxState(sandbox);
  const deletion = DELETION[deletionStatus(sandbox) ?? ''];
  return (
    <>
      <StatusText tone={tone}>{label}</StatusText>
      {deletion ? <RowLine className={deletion.ink}>{deletion.label}</RowLine> : null}
      {removed && sandbox.archived_at && deletionStatus(sandbox) !== 'deleted' ? (
        <RowLine>Removed from the list</RowLine>
      ) : null}
      {sandbox.last_incident ? (
        <RowLine className="truncate !text-status-error">
          <span title={timeTitle(sandbox.last_incident_at)}>
            Incident: {sandbox.last_incident.replace(/[._]+/g, ' ')}
          </span>
        </RowLine>
      ) : null}
    </>
  );
}
