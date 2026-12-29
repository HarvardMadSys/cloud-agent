import Link from 'next/link';
import type { ReactNode } from 'react';

import type { AdminAttempt, AdminRunDetail } from '@/lib/api/adminRuns';
import { Fact, Facts } from '@/components/ui/Facts';

import { runResourceCells, type TurnResourceCells } from './presentTurnResources';
import { AccountName } from '../accountNames';
import { adminSandboxHref } from '../adminLinks';
import { ServerName } from '../serverName';
import { EMPTY_VALUE, DETAIL_LINK as LINK, ID_LINK } from '../console';
import { TimeWithUtc } from '../shared';
import { WorkplaceFact } from '../workplace';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

/** A value the turn has none of, set quietly. */
function none(text: string): ReactNode {
  return <span className={EMPTY_VALUE}>{text}</span>;
}

/** A figure, with what it covers on hover. */
function Used({ cell: { text, title } }: { cell: TurnResourceCells['cpu'] }) {
  return <span title={title}>{text}</span>;
}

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
    ['Repository', <WorkplaceFact key="repository" of={run} />],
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
        none('Unknown host')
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
  // Of every run of the turn; the resources below are the latest one's.
  const used = runResourceCells(run.resource_summary);
  facts.push(
    ['CPU used', <Used key="cpu" cell={used.cpu} />],
    ['Peak memory', <Used key="memory" cell={used.memory} />],
    ['Measured', <Used key="measured" cell={used.state} />],
  );
  facts.push(['Turn', String(run.turn_no)]);
  facts.push([
    'Session',
    sessionHref && run.thread_id ? (
      <Link key="session" href={sessionHref} className={ID_LINK}>
        {run.thread_id}
      </Link>
    ) : (
      none('Unavailable')
    ),
  ]);

  return (
    <Facts look="columns">
      {facts.map(([label, value]) => (
        <Fact key={label} label={label}>
          {value}
        </Fact>
      ))}
    </Facts>
  );
}
