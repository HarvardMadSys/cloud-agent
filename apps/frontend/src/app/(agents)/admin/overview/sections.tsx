'use client';

// The admin Overview's areas. Each shows one thing an administrator may need
// to act on and links to the page where they act, narrowed to what it counted.

import Link from 'next/link';

import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';
import type { AdminOverview, AdminOverviewTopUsers } from '@/lib/api/adminOverview';

import { AccountName } from '../accountNames';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  EMPTY_VALUE,
  Fact,
  Facts,
  FINE_PRINT,
  NUMERIC,
} from '../console';
import { describeActor, describeAuditEntry, describeWhen, auditOutcome } from '../audit/describe';
import { State } from '../hosts/ComputeServerList';
import type { ServerSummary } from '../hosts/serverStatus';
import { dateTime, number, timeTitle } from '../shared';
import { compactCount, notFinal, reportedTokens } from '../usage/dashboard';
import {
  EMPTY_LINE,
  LIST_HEADING,
  LIST_ROW,
  OverviewSection,
  type AreaRead,
} from './OverviewSection';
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

/** How many rows a list shows before its link to the rest. */
const LIST_ROWS = 5;

interface AreaProps<T> {
  read: AreaRead<T>;
  onRetry: () => void;
}

export function PendingApplicationsSection({ read, onRetry }: AreaProps<AdminOverview>) {
  return (
    <OverviewSection
      title="Waiting for approval"
      href={PENDING_HREF}
      action="Review"
      read={read}
      onRetry={onRetry}
    >
      {({ pending_applications: pending }) =>
        pending.count === 0 ? (
          <p className={EMPTY_LINE}>No applications are waiting.</p>
        ) : (
          <Facts>
            <Fact label="Waiting for review">{number(pending.count)}</Fact>
            {pending.oldest_submitted_at && (
              <Fact label="The oldest has waited">
                <time
                  dateTime={pending.oldest_submitted_at}
                  title={`Submitted ${timeTitle(pending.oldest_submitted_at)}`}
                >
                  {waitedFor(pending.oldest_submitted_at)}
                </time>
              </Fact>
            )}
          </Facts>
        )
      }
    </OverviewSection>
  );
}

export function FailedTurnsSection({ read, onRetry }: AreaProps<AdminOverview>) {
  const window = read.data?.failed_turns;
  return (
    <OverviewSection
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
          <p className={EMPTY_LINE}>No turn created in the last 24 hours has failed.</p>
        ) : (
          <>
            <Facts>
              <Fact label="Failed">{number(failed.count)}</Fact>
            </Facts>
            <p className={`mt-2 ${FINE_PRINT}`}>
              {failed.count === 1 ? 'Turn' : 'Turns'} created in the last 24 hours that failed. A
              turn still running is not counted until it ends.
            </p>
          </>
        )
      }
    </OverviewSection>
  );
}

export function ServersSection({ read, onRetry }: AreaProps<ServerSummary[]>) {
  return (
    <OverviewSection
      title="Servers"
      href={SERVERS_HREF}
      action="Open Servers"
      read={read}
      onRetry={onRetry}
    >
      {(servers) =>
        servers.length === 0 ? (
          <p className={EMPTY_LINE}>No servers yet.</p>
        ) : (
          <Servers servers={servers} />
        )
      }
    </OverviewSection>
  );
}

function Servers({ servers }: { servers: ServerSummary[] }) {
  const online = servers.filter(isOnline).length;
  const attention = servers.filter((server) => !isOnline(server));
  const leases = soonestLeases(servers, LIST_ROWS);
  return (
    <>
      <Facts>
        <Fact label="Servers">
          {number(online)} of {number(servers.length)} online
        </Fact>
      </Facts>
      {attention.length > 0 && (
        <>
          <h3 className={LIST_HEADING}>Servers not online</h3>
          <ul aria-label="Servers not online">
            {attention.slice(0, LIST_ROWS).map((server) => (
              <li key={server.key} className={LIST_ROW}>
                <span className="min-w-0 truncate text-foreground" title={server.name}>
                  {server.name}
                </span>
                <span className="shrink-0">
                  <State label={server.status} />
                </span>
              </li>
            ))}
            {attention.length > LIST_ROWS && (
              <li className="py-2.5 text-xs text-muted">
                and {number(attention.length - LIST_ROWS)} more
              </li>
            )}
          </ul>
        </>
      )}
      {leases.length > 0 && (
        <>
          <h3 className={LIST_HEADING}>Leases ending first</h3>
          <ul aria-label="Leases ending first">
            {leases.map((server) => (
              <li key={server.key} className={LIST_ROW}>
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
        </>
      )}
    </>
  );
}

export function TopUsersSection({ read, onRetry }: AreaProps<AdminOverviewTopUsers>) {
  // The window the server counted, so a later read (Retry included) and the
  // Usage link follow the week up to that read.
  const window = read.data;
  return (
    <OverviewSection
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
          <p className={EMPTY_LINE}>No turns were created in the last {USAGE_DAYS} days.</p>
        ) : (
          <TopUsers usage={usage} />
        )
      }
    </OverviewSection>
  );
}

function TopUsers({ usage }: { usage: AdminOverviewTopUsers }) {
  const groups = usage.by_user.groups.slice(0, LIST_ROWS);
  const unfinished = notFinal(usage.summary);
  return (
    <>
      <table className={`${DATA_TABLE} table-fixed`}>
        <thead>
          <tr>
            <th scope="col" className={`${DATA_TH} !pl-0`}>
              User
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC} w-20`}>
              Turns
            </th>
            <th scope="col" className={`${DATA_TH} ${NUMERIC} w-20 !pr-0`}>
              Tokens
            </th>
          </tr>
        </thead>
        <tbody>
          {groups.map((group) => {
            const tokens = reportedTokens(group.usage);
            return (
              <tr key={group.key ?? 'unknown'} className={DATA_ROW}>
                <th scope="row" className={`${DATA_TD} truncate !pl-0 text-left font-normal`}>
                  {group.key === null ? (
                    <span className={EMPTY_VALUE}>Unknown user</span>
                  ) : (
                    <AccountName id={group.key} />
                  )}
                </th>
                <td className={`${DATA_TD} ${NUMERIC} text-muted`}>
                  {number(group.usage.run_count)}
                </td>
                <td
                  className={`${DATA_TD} ${NUMERIC} !pr-0 text-foreground`}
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
        <p className={`mt-2 ${FINE_PRINT}`} title={unfinished.detail.join('\n') || undefined}>
          Not final: {unfinished.clauses.join(' · ')}.
        </p>
      )}
    </>
  );
}

/** What the area lists, said once as its scope's tooltip. */
const SENSITIVE_SCOPE =
  'Suspensions, withdrawn access, deletions, role changes, sign-up rules, settings changes, server removals and lease policy, by administrators and break-glass access';

export function SensitiveActionsSection({
  read,
  onRetry,
  userId,
  definitions,
}: AreaProps<AdminOverview> & {
  userId: string | null;
  /** Setting names for settings changes; without them a change names its key. */
  definitions: HostSettingDefinition[];
}) {
  return (
    <OverviewSection
      title="Sensitive actions"
      scope="Latest, by people"
      scopeTitle={SENSITIVE_SCOPE}
      href={AUDIT_HREF}
      action="Open audit log"
      read={read}
      onRetry={onRetry}
    >
      {({ sensitive_events: events }) =>
        events.length === 0 ? (
          <p className={EMPTY_LINE}>No sensitive actions recorded.</p>
        ) : (
          <ul>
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
    </OverviewSection>
  );
}

const TONE: Record<string, string> = {
  alert: 'font-medium text-status-error',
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
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-0.5 border-b border-border/60 py-2.5 text-sm leading-5 sm:grid-cols-[10rem_minmax(0,1fr)_auto]">
      <span
        title={actor.title}
        className={`truncate text-xs sm:text-sm ${actor.tone ? TONE[actor.tone] : 'text-secondary'}`}
      >
        {actor.label}
      </span>
      <Link
        href={auditEventHref(entry)}
        prefetch={false}
        className="ui-focus-ring col-span-2 row-start-2 min-w-0 rounded text-foreground underline-offset-2 hover:text-accent hover:underline sm:col-span-1 sm:row-start-1 sm:col-start-2"
      >
        {(outcome === 'refused' || outcome === 'failed') && (
          <span className="mr-1.5 font-medium text-status-error">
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
