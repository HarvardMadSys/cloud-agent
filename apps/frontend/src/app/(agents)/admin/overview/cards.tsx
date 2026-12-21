'use client';

// The admin Overview's cards. Each shows one thing an administrator may need
// to act on and links to the page where they act, narrowed to what it counted.

import Link from 'next/link';

import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import type { AdminOverview, AdminOverviewTopUsers } from '@/lib/api/adminOverview';

import { describeActor, describeAuditEntry, describeWhen, auditOutcome } from '../audit/describe';
import { State } from '../hosts/ComputeServerList';
import type { ServerSummary } from '../hosts/serverStatus';
import { dateTime, number, timeTitle } from '../shared';
import { compactCount, notFinal, reportedTokens } from '../usage/dashboard';
import { adminUserHref } from '../userLinks';
import { Empty, Headline, OverviewCard, type CardRead } from './OverviewCard';
import {
  AUDIT_HREF,
  auditEventHref,
  failedTurnsHref,
  isOnline,
  leaseLeft,
  PENDING_HREF,
  SERVERS_HREF,
  soonestLeases,
  USAGE_DAYS,
  USAGE_HREF,
  usageHref,
  waitedFor,
} from './present';

/** How many rows a list card shows before its link to the rest. */
const LIST_ROWS = 5;

const ROW_LINK =
  'ui-focus-ring min-w-0 truncate rounded text-foreground underline-offset-2 hover:text-accent hover:underline';

interface CardProps<T> {
  read: CardRead<T>;
  onRetry: () => void;
}

export function PendingApplicationsCard({ read, onRetry }: CardProps<AdminOverview>) {
  return (
    <OverviewCard
      title="Waiting for approval"
      href={PENDING_HREF}
      action="Review"
      read={read}
      onRetry={onRetry}
    >
      {({ pending_applications: pending }) =>
        pending.count === 0 ? (
          <Empty>No applications are waiting.</Empty>
        ) : (
          <>
            <Headline>{number(pending.count)}</Headline>
            <p className="mt-1 text-[13px] text-muted">
              {pending.count === 1 ? 'Application' : 'Applications'} waiting for review.
              {pending.oldest_submitted_at && (
                <>
                  {' '}
                  The oldest has waited{' '}
                  <time
                    dateTime={pending.oldest_submitted_at}
                    title={`Submitted ${timeTitle(pending.oldest_submitted_at)}`}
                    className="font-medium text-foreground"
                  >
                    {waitedFor(pending.oldest_submitted_at)}
                  </time>
                  .
                </>
              )}
            </p>
          </>
        )
      }
    </OverviewCard>
  );
}

export function FailedTurnsCard({ read, onRetry }: CardProps<AdminOverview>) {
  const window = read.data?.failed_turns;
  return (
    <OverviewCard
      title="Failed turns"
      scope="Last 24 hours"
      scopeTitle={
        window
          ? `Turns created from ${dateTime(window.since)} to ${dateTime(window.until)}`
          : undefined
      }
      href={window ? failedTurnsHref(window) : '/admin/activity'}
      action="Open in Activity"
      read={read}
      onRetry={onRetry}
    >
      {({ failed_turns: failed }) =>
        failed.count === 0 ? (
          <Empty>No turn created in the last 24 hours has failed.</Empty>
        ) : (
          <>
            <Headline>{number(failed.count)}</Headline>
            <p className="mt-1 text-[13px] text-muted">
              {failed.count === 1 ? 'Turn' : 'Turns'} created in the last 24 hours that failed. A
              turn still running is not counted until it ends.
            </p>
          </>
        )
      }
    </OverviewCard>
  );
}

export function ServersCard({ read, onRetry }: CardProps<ServerSummary[]>) {
  return (
    <OverviewCard
      title="Servers"
      href={SERVERS_HREF}
      action="Open Servers"
      read={read}
      onRetry={onRetry}
    >
      {(servers) =>
        servers.length === 0 ? <Empty>No servers yet.</Empty> : <Servers servers={servers} />
      }
    </OverviewCard>
  );
}

function Servers({ servers }: { servers: ServerSummary[] }) {
  const online = servers.filter(isOnline).length;
  const attention = servers.filter((server) => !isOnline(server));
  const leases = soonestLeases(servers, LIST_ROWS);
  return (
    <>
      <Headline>
        {number(online)}
        <span className="text-base font-medium text-muted">
          {' '}
          of {number(servers.length)} online
        </span>
      </Headline>
      {attention.length > 0 && (
        <ul aria-label="Servers not online" className="mt-3 space-y-1.5">
          {attention.slice(0, LIST_ROWS).map((server) => (
            <li key={server.key} className="flex items-center justify-between gap-3 text-[13px]">
              <span className="min-w-0 truncate text-foreground" title={server.name}>
                {server.name}
              </span>
              <span className="shrink-0">
                <State label={server.status} />
              </span>
            </li>
          ))}
          {attention.length > LIST_ROWS && (
            <li className="text-xs text-muted">and {number(attention.length - LIST_ROWS)} more</li>
          )}
        </ul>
      )}
      {leases.length > 0 && (
        <div className="mt-4">
          <h3 className="text-xs font-medium text-muted">Leases ending first</h3>
          <ul aria-label="Leases ending first" className="mt-1.5 space-y-1.5">
            {leases.map((server) => (
              <li key={server.key} className="flex items-center justify-between gap-3 text-[13px]">
                <span className="min-w-0 truncate text-foreground" title={server.name}>
                  {server.name}
                </span>
                <time
                  dateTime={server.expiresAt ?? undefined}
                  title={timeTitle(server.expiresAt)}
                  className="shrink-0 tabular-nums text-muted"
                >
                  {leaseLeft(server.expiresAt ?? '')}
                </time>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

export function TopUsersCard({ read, onRetry }: CardProps<AdminOverviewTopUsers>) {
  // The window the server counted, so a later read (Retry included) and the
  // Usage link follow the week up to that read.
  const window = read.data;
  return (
    <OverviewCard
      title="Top token users"
      scope={`Last ${USAGE_DAYS} days`}
      scopeTitle={
        window
          ? `Turns created from ${dateTime(window.since)} to ${dateTime(window.until)}, with the tokens their agents reported`
          : undefined
      }
      href={window ? usageHref(window) : USAGE_HREF}
      action="Open Usage"
      read={read}
      onRetry={onRetry}
    >
      {(usage) =>
        usage.summary.run_count === 0 ? (
          <Empty>No turns were created in the last {USAGE_DAYS} days.</Empty>
        ) : (
          <TopUsers usage={usage} />
        )
      }
    </OverviewCard>
  );
}

function TopUsers({ usage }: { usage: AdminOverviewTopUsers }) {
  const groups = usage.by_user.groups.slice(0, LIST_ROWS);
  const unfinished = notFinal(usage.summary);
  return (
    <>
      <table className="mt-3 w-full table-fixed text-[13px]">
        <thead>
          <tr className="text-left text-xs text-muted">
            <th scope="col" className="pb-1 font-medium">
              User
            </th>
            <th scope="col" className="w-14 pb-1 text-right font-medium">
              Turns
            </th>
            <th scope="col" className="w-16 pb-1 text-right font-medium">
              Tokens
            </th>
          </tr>
        </thead>
        <tbody>
          {groups.map((group) => {
            const tokens = reportedTokens(group.usage);
            return (
              <tr key={group.key ?? 'unknown'}>
                <th scope="row" className="truncate py-1 pr-2 text-left font-normal">
                  {group.key === null ? (
                    <span className="text-muted">Unknown user</span>
                  ) : (
                    <Link
                      href={adminUserHref(group.key)}
                      prefetch={false}
                      title={group.key}
                      className={`${ROW_LINK} font-mono`}
                    >
                      {group.key}
                    </Link>
                  )}
                </th>
                <td className="py-1 text-right tabular-nums text-muted">
                  {number(group.usage.run_count)}
                </td>
                <td
                  className="py-1 text-right tabular-nums text-foreground"
                  title={tokens === null ? 'No usage reported yet' : `${number(tokens)} tokens`}
                >
                  {compactCount(tokens)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {unfinished.clauses.length > 0 && (
        <p className="mt-3 text-xs text-muted" title={unfinished.detail.join('\n') || undefined}>
          Not final: {unfinished.clauses.join(' · ')}.
        </p>
      )}
    </>
  );
}

/** What the card lists, said once as its scope's tooltip. */
const SENSITIVE_SCOPE =
  'Suspensions, withdrawn access, deletions, role changes, sign-up rules, settings changes, server removals and lease policy, by administrators and break-glass access';

export function SensitiveActionsCard({
  read,
  onRetry,
  userId,
  definitions,
}: CardProps<AdminOverview> & {
  userId: string | null;
  /** Setting names for settings changes; without them a change names its key. */
  definitions: HostSettingDefinition[];
}) {
  return (
    <OverviewCard
      title="Sensitive actions"
      scope="Latest, by people"
      scopeTitle={SENSITIVE_SCOPE}
      href={AUDIT_HREF}
      action="Open audit log"
      read={read}
      onRetry={onRetry}
      className="col-span-full"
    >
      {({ sensitive_events: events }) =>
        events.length === 0 ? (
          <Empty>No sensitive actions recorded.</Empty>
        ) : (
          <ul className="mt-2 divide-y divide-border">
            {events.map((entry) => (
              <SensitiveAction
                key={entry.id}
                entry={entry}
                userId={userId}
                definitions={definitions}
              />
            ))}
          </ul>
        )
      }
    </OverviewCard>
  );
}

const TONE: Record<string, string> = {
  alert: 'font-medium text-red-600 dark:text-red-400',
  quiet: 'text-muted',
};

function SensitiveAction({
  entry,
  userId,
  definitions,
}: {
  entry: AdminAuditLogEntry;
  userId: string | null;
  definitions: HostSettingDefinition[];
}) {
  const actor = describeActor(entry, userId);
  const outcome = auditOutcome(entry);
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 gap-y-0.5 py-2 text-[13px] sm:grid-cols-[9rem_minmax(0,1fr)_auto]">
      <span
        title={actor.title}
        className={`truncate text-xs sm:text-[13px] ${actor.tone ? TONE[actor.tone] : 'text-muted'}`}
      >
        {actor.label}
      </span>
      <Link
        href={auditEventHref(entry)}
        prefetch={false}
        className="ui-focus-ring col-span-2 row-start-2 min-w-0 rounded text-foreground underline-offset-2 hover:text-accent hover:underline sm:col-span-1 sm:row-start-1 sm:col-start-2"
      >
        {(outcome === 'refused' || outcome === 'failed') && (
          <span className="mr-1.5 font-medium text-red-600 dark:text-red-400">
            {outcome === 'refused' ? 'Refused' : 'Failed'}
          </span>
        )}
        {describeAuditEntry(entry, definitions)}
      </Link>
      <time
        dateTime={entry.created_at}
        title={timeTitle(entry.created_at)}
        className="col-start-2 row-start-1 shrink-0 text-xs tabular-nums text-muted sm:col-start-3"
      >
        {describeWhen(entry.created_at)}
      </time>
    </li>
  );
}
