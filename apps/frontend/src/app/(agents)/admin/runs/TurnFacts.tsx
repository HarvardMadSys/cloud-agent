import Link from 'next/link';
import type { ReactNode } from 'react';

import type { AdminAttempt, AdminRunDetail } from '@/lib/api/adminRuns';

import { AccountName } from '../accountNames';
import { adminSandboxHref } from '../adminLinks';
import { ServerName } from '../serverName';
import { CARD, TimeWithUtc } from '../shared';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

const LINK = 'text-accent hover:underline';
const ID_LINK = `font-mono text-xs ${LINK}`;

/**
 * Who ran the turn, on what and where, and when. The user, session, sandbox
 * and server open their own pages; the IDs are what those pages find them by.
 */
export function TurnFacts({
  detail,
  latest,
  first,
  startup,
  sessionHref,
}: {
  detail: AdminRunDetail;
  /** The run that produced, or is producing, the turn's result. */
  latest: AdminAttempt | undefined;
  first: AdminAttempt | undefined;
  /** The latest run's startup time, when measurement recorded one. */
  startup: ReactNode | null;
  sessionHref: string | null;
}) {
  const { run } = detail;
  const facts: [string, ReactNode][] = [
    ['User', <AccountName key="user" id={run.user_id} />],
    ['Repository', run.repo ?? 'None (Scratch)'],
    ['Agent', run.runtime],
    ['Model', run.model],
    ['Effort', run.reasoning_effort || 'Auto'],
    ['Sandbox profile', run.execution_profile],
    ['Created', <TimeWithUtc key="created" value={run.created_at} />],
  ];
  if (first) facts.push(['Started', <TimeWithUtc key="started" value={first.started_at} />]);
  if (latest?.finished_at && TERMINAL.has(run.state)) {
    facts.push(['Finished', <TimeWithUtc key="finished" value={latest.finished_at} />]);
  }
  if (startup) facts.push(['Startup', startup]);
  if (latest) {
    facts.push([
      'Server',
      latest.host ? (
        <ServerName host={latest.host} reported={latest.physical_host} link className={LINK} />
      ) : (
        'Unknown host'
      ),
    ]);
  }
  if (detail.sandbox_id) {
    facts.push([
      'Sandbox',
      <Link key="sandbox" href={adminSandboxHref(detail.sandbox_id)} className={ID_LINK}>
        {detail.sandbox_id}
      </Link>,
    ]);
  }
  facts.push(['Turn', String(run.turn_no)]);
  facts.push([
    'Session',
    sessionHref && run.thread_id ? (
      <Link key="session" href={sessionHref} className={ID_LINK}>
        {run.thread_id}
      </Link>
    ) : (
      'Unavailable'
    ),
  ]);

  return (
    <dl className={`${CARD} mt-5 grid grid-cols-2 gap-5 p-5 text-sm lg:grid-cols-3`}>
      {facts.map(([label, value]) => (
        <div key={label} className="min-w-0">
          <dt className="text-xs text-gray-500 dark:text-gray-400">{label}</dt>
          <dd className="mt-1 break-words text-gray-800 dark:text-gray-200">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
