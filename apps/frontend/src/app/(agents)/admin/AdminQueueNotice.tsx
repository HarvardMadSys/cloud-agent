'use client';

import type { AdminQueueStatus } from '@/lib/api/queueStatus';

import { ConsoleNotice } from './AdminNoticePlace';
import { useAdminQueueStatus } from './adminReads';

function environmentHasOne(variable: string): string {
  return ` The control plane’s environment has a value for ${variable}: save that one.`;
}

function turns(count: number): string {
  return count === 1 ? '1 turn' : `${count} turns`;
}

const SERVERS = { href: '/admin/hosts', action: 'Open Servers' };

export function queueNoticeText(
  status: AdminQueueStatus,
): { text: string; href: string; action: string } | null {
  const queue = status.queue;
  if (status.alarm === '') return null;
  if (status.alarm === 'execution_unconfigured') {
    const signingKey = Boolean(queue.control_signing_key_missing);
    const both = signingKey && Boolean(queue.sandbox_manager_credential_missing);
    let empty = 'the sandbox manager credential is';
    if (signingKey) empty = 'the host and worker signing key is';
    if (both) empty = 'the sandbox manager credential and the host and worker signing key are';
    const fix = [
      queue.sandbox_manager_credential_in_environment
        ? environmentHasOne('AGENT_SANDBOX_MANAGER_TOKEN')
        : '',
      queue.control_signing_key_in_environment
        ? environmentHasOne('AGENT_CONTROL_TOKEN_SECRET')
        : '',
    ].join('');
    return {
      text: `No turn can start: ${empty} empty, so every server is refused work.${fix}`,
      href: '/admin/settings',
      action: 'Open Settings',
    };
  }
  const queued = turns(queue.queued ?? 0);
  if (status.alarm === 'queued_without_host') {
    const unavailable = turns(queue.unavailable ?? 0);
    return {
      text: `${queued} waiting past the alert age; ${unavailable} of them have no online server that may run them.`,
      ...SERVERS,
    };
  }
  if (status.alarm === 'queue_not_starting') {
    return { text: `${queued} waiting past the alert age and none is running.`, ...SERVERS };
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
  return {
    text: 'The queue could not be read, so whether turns are starting is unknown.',
    ...SERVERS,
  };
}

/**
 * The same decision the queue monitor sends to the operator's webhook, which a deployment may not
 * have set.
 */
export function AdminQueueNotice() {
  const status = useAdminQueueStatus();
  const notice = status ? queueNoticeText(status) : null;
  if (!notice) return null;
  return <ConsoleNotice tone="alarm" lead="Turns are not starting." {...notice} />;
}
