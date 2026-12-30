'use client';

import type { AdminQueueStatus } from '@/lib/api/queueStatus';

import { ConsoleNotice } from './AdminNoticePlace';
import { useAdminQueueStatus } from './adminReads';

function turns(count: number): string {
  return count === 1 ? '1 turn' : `${count} turns`;
}

const SERVERS = { href: '/admin/servers', action: 'Open Servers' };

/** What an alarm that the Servers page explains says of the turns that wait. */
function waitingTurnsText(status: AdminQueueStatus): string {
  const { alarm, queue, servers_to_update, removed_servers } = status;
  const queued = turns(queue.queued ?? 0);
  if (alarm === 'queued_without_host')
    return `${queued} waiting past the alert age; ${turns(queue.unavailable ?? 0)} of them have no online server that may run them.`;
  if (alarm === 'queued_for_server_update')
    return `${turns(queue.update_outstanding ?? 0)} waiting past the alert age for ${servers_to_update.join(', ')}. No turn starts there until the server is updated.`;
  if (alarm === 'queued_without_storage')
    return `${turns(queue.storage_low ?? 0)} waiting for a new sandbox, and every server that could run them is short of storage or memory. Tasks whose sandbox is on a server go on.`;
  if (alarm === 'queued_for_removed_host')
    return `${turns(queue.host_removed ?? 0)} waiting for a task’s server that was removed${removed_servers.length ? `: ${removed_servers.join(', ')}` : ''}. Such a turn starts only if that server is added back. Its owner can start a new task instead.`;
  if (alarm === 'queue_not_starting')
    return `${queued} waiting past the alert age and none is running.`;
  if (alarm === 'queue_health_unavailable')
    return 'The queue could not be read, so whether turns are starting is unknown.';
  return `${queued} waiting past the alert age.`;
}

export function queueNoticeText(
  status: AdminQueueStatus,
): { text: string; href: string; action: string } | null {
  const queue = status.queue;
  if (status.alarm === '') return null;
  if (status.alarm === 'execution_unconfigured') {
    const fix = queue.control_signing_key_in_environment
      ? ' The control plane’s environment has a value for AGENT_CONTROL_TOKEN_SECRET: save that one.'
      : '';
    return {
      text: `No turn can start: the server signing key is empty, so every server is refused work.${fix}`,
      href: '/admin/settings/security',
      action: 'Open Settings',
    };
  }
  if (status.alarm === 'sandbox_restore_failing') {
    const failing = queue.restore_failing ?? 0;
    const sandboxes = failing === 1 ? '1 sandbox' : `${failing} sandboxes`;
    return {
      text: `Servers keep failing to restore ${sandboxes} that a message waits for. Each stays in its checkpoint and is tried again when a server can take it.`,
      href: '/admin/sandboxes',
      action: 'Open Sandboxes',
    };
  }
  return { text: waitingTurnsText(status), ...SERVERS };
}

/**
 * The same decision the queue monitor sends to the operator's webhook, which a deployment may not
 * have set.
 */
export function AdminQueueNotice() {
  const status = useAdminQueueStatus();
  const notice = status ? queueNoticeText(status) : null;
  if (!status || !notice) return null;
  // Other servers go on there.
  const lead =
    status.alarm === 'queued_for_server_update' || status.alarm === 'queued_for_removed_host'
      ? 'Some turns are not starting.'
      : 'Turns are not starting.';
  return <ConsoleNotice tone="alarm" lead={lead} {...notice} />;
}
