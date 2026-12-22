'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';

import { getAdminQueueStatus, type AdminQueueStatus } from '@/lib/api/queueStatus';

/** How often an open admin page asks again; the server answers from a 15 s look. */
export const ADMIN_QUEUE_POLL_MS = 60_000;

function environmentHasOne(variable: string): string {
  return ` The control plane’s environment has a value for ${variable}: save that one.`;
}

function turns(count: number): string {
  return count === 1 ? '1 turn' : `${count} turns`;
}

const SERVERS = { href: '/admin/hosts', action: 'Open Servers' };

/** What the queue monitor decided, said for an administrator, and where to act. */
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
  return {
    text: 'The queue could not be read, so whether turns are starting is unknown.',
    ...SERVERS,
  };
}

/**
 * Turns are not starting, on every admin page, for as long as that lasts.
 *
 * The same decision the queue monitor sends to the operator's webhook (#1532),
 * which a deployment may not have set. A failed read shows nothing new.
 */
export function AdminQueueNotice() {
  const [status, setStatus] = useState<AdminQueueStatus | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const read = () => {
      getAdminQueueStatus(controller.signal)
        .then((next) => {
          if (!controller.signal.aborted) setStatus(next);
        })
        .catch(() => undefined);
    };
    read();
    const timer = setInterval(read, ADMIN_QUEUE_POLL_MS);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, []);

  const notice = status ? queueNoticeText(status) : null;
  if (!notice) return null;
  return (
    <div
      role="alert"
      lang="en"
      data-alarm={status?.alarm}
      className="mt-4 flex items-start gap-3 rounded-2xl border border-red-200 bg-red-50 px-4 py-3.5 text-sm leading-6 text-red-950 shadow-subtle dark:border-red-900 dark:bg-red-950/30 dark:text-red-100"
    >
      <span aria-hidden className="mt-2 h-2 w-2 shrink-0 rounded-full bg-red-500 dark:bg-red-300" />
      <p>
        <span className="font-semibold">Turns are not starting.</span> {notice.text}{' '}
        <Link href={notice.href} className="font-semibold underline underline-offset-2">
          {notice.action}
        </Link>
      </p>
    </div>
  );
}
