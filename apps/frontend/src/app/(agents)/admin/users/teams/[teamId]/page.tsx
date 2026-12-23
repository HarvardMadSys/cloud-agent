'use client';

// Admin → Users → Teams → one team: its members past and present, the
// requests waiting on its owner, its invitation links and its audit history.
// Read-only. Each person is named as every admin page names an account. A member
// who can no longer use Agent shows why in place of the plain membership, and
// an owner who cannot is said first.

import { StatusText } from '@/components/ui/StatusText';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';

import {
  getAdminTeam,
  listAdminTeamAudit,
  personLabel,
  personName,
  type AdminTeamAuditEvent,
  type AdminTeamDetail,
  type AdminTeamMember,
  type AdminTeamPerson,
  type AdminTeamSummary,
} from '@/lib/api/adminTeams';
import { getErrorMessage } from '@/lib/utils/errors';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { AccountName } from '../../../accountNames';
import { AdminNavigation } from '../../../AdminNavigation';
import { describeTeamEvent } from '../describe';
import { cannotAct, OwnerNotice, OwnerStanding, StandingPill } from '../standing';
import { ADMIN_PAGE } from '../../../adminPage';
import { DETAIL_COLUMN, DETAIL_LINK, FINE_PRINT, PAGE_STACK, DetailLines } from '../../../console';
import { accessDenied, AdminRequired, LoadMore, Time } from '../../../shared';

/** A cell of the members table that stays on one line; the table scrolls sideways instead. */
const CELL = `${DATA_TD} whitespace-nowrap`;
const ROLE_LABELS = { owner: 'Owner', admin: 'Admin', member: 'Member' } as const;
const STATE_LABELS = { active: 'Member', left: 'Left', removed: 'Removed' } as const;

/** A membership's status: why an active member's account cannot act, else its own state. */
function MemberStatus({ member }: { member: AdminTeamMember }) {
  if (member.state !== 'active')
    return (
      <span className="text-secondary">
        {STATE_LABELS[member.state]} <Time value={member.departed_at} />
      </span>
    );
  if (cannotAct(member.standing)) return <StandingPill standing={member.standing} />;
  return <span className="text-foreground">{STATE_LABELS.active}</span>;
}

/**
 * Someone in the team, as every admin page names an account. Until the account
 * is read, the name the team page has for them stands in. `withState` is off
 * where the page says why they cannot act itself.
 */
function Person({ person, withState = true }: { person: AdminTeamPerson; withState?: boolean }) {
  return (
    <AccountName
      id={person.user_id}
      recorded={personName(person) ?? person.email}
      withState={withState}
    />
  );
}

/** The team's current members in the People view; a deleted team has none. */
function ShowInPeople({ team }: { team: AdminTeamSummary }) {
  if (team.state !== 'active') return null;
  return (
    <Link
      href={`/admin/users?team=${encodeURIComponent(team.id)}`}
      className={`text-sm ${DETAIL_LINK}`}
    >
      Show in People
    </Link>
  );
}

/** The team's members, those still in it first, then those who left or were removed. */
function Members({ team, detail }: { team: AdminTeamSummary; detail: AdminTeamDetail }) {
  const active = detail.members.filter((member) => member.state === 'active');
  const departed = detail.members.filter((member) => member.state !== 'active');
  return (
    <Section
      id="team-members"
      title={`Members (${active.length})`}
      actions={<ShowInPeople team={team} />}
    >
      <TableScroll label="Members table">
        <table className={`${DATA_TABLE} min-w-[560px]`}>
          <thead>
            <tr>
              {['Person', 'Role', 'Joined', 'Status'].map((column) => (
                <th key={column} scope="col" className={`${DATA_TH} first:pl-0`}>
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...active, ...departed].map((member) => (
              <tr key={member.user_id} className={DATA_ROW}>
                <td className={`${DATA_TD} pl-0`}>
                  <Person person={member} withState={member.state !== 'active'} />
                </td>
                <td className={CELL}>{ROLE_LABELS[member.role]}</td>
                <td className={`${CELL} text-xs text-muted`}>
                  <Time value={member.joined_at} />
                </td>
                <td className={CELL}>
                  <MemberStatus member={member} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
      {detail.departed_member_count > departed.length && (
        <p className={`pt-2 ${FINE_PRINT}`}>
          Showing the latest {departed.length} of {detail.departed_member_count} people who left or
          were removed.
        </p>
      )}
    </Section>
  );
}

/**
 * The requests waiting on the team's owner. The list holds the oldest ones
 * only; `waiting` is the team's count of all of them.
 */
function JoinRequests({ detail, waiting }: { detail: AdminTeamDetail; waiting: number }) {
  const listed = detail.join_requests.length;
  return (
    <Section id="team-requests" title={`Waiting to join (${waiting})`}>
      {listed ? (
        <ul>
          {detail.join_requests.map((request) => (
            <li
              key={request.id}
              className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b border-border/60 py-2.5 text-sm leading-5 last:border-b-0"
            >
              <Person person={request} />
              <p className="text-xs text-muted">
                Asked <Time value={request.created_at} /> · expires{' '}
                <Time value={request.expires_at} />
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState>No open requests.</EmptyState>
      )}
      {listed > 0 && waiting > listed && (
        <p className={`pt-2 ${FINE_PRINT}`}>
          Showing the oldest {listed} of {waiting}.
        </p>
      )}
    </Section>
  );
}

export default function AdminTeamPage() {
  const { teamId } = useParams<{ teamId: string }>();
  const [detail, setDetail] = useState<AdminTeamDetail | null>(null);
  const [events, setEvents] = useState<AdminTeamAuditEvent[] | null>(null);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const [denied, setDenied] = useState(false);
  const request = useRef<AbortController | null>(null);

  const fail = useCallback((cause: unknown) => {
    if (accessDenied(cause)) setDenied(true);
    else if ((cause as { statusCode?: number }).statusCode === 404) setMissing(true);
    else setError(getErrorMessage(cause));
  }, []);

  const load = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setError(null);
    try {
      const [team, audit] = await Promise.all([
        getAdminTeam(teamId, controller.signal),
        listAdminTeamAudit(teamId, null, controller.signal),
      ]);
      if (controller.signal.aborted) return;
      setDetail(team);
      setEvents(audit.events);
      setNextBefore(audit.next_before);
    } catch (cause) {
      if (!controller.signal.aborted) fail(cause);
    }
  }, [teamId, fail]);

  useEffect(() => {
    void load();
    return () => request.current?.abort();
  }, [load]);

  async function showOlder(before: number) {
    setLoadingMore(true);
    try {
      const page = await listAdminTeamAudit(teamId, before);
      setEvents((current) => [...(current ?? []), ...page.events]);
      setNextBefore(page.next_before);
    } catch (cause) {
      fail(cause);
    } finally {
      setLoadingMore(false);
    }
  }

  if (denied) return <AdminRequired />;

  const team = detail?.team;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          back={<BackLink href="/admin/users/teams">Admin · Users · Teams</BackLink>}
          title={team?.name ?? (missing ? 'Team not found' : 'Team')}
        >
          <DetailLines
            states={
              team?.state === 'deleted' && (
                <StatusText tone="neutral">
                  <span>
                    Deleted <Time value={team.deleted_at} />
                  </span>
                </StatusText>
              )
            }
            id={teamId}
          />
        </PageHeader>
        <AdminNavigation current="users" />
        <OwnerNotice detail={detail} />

        {error && (
          <RetryNotice
            className="text-sm"
            message={error}
            label="Retry"
            onRetry={() => void load()}
          />
        )}
        {missing && <EmptyState>There is no team with this id.</EmptyState>}
        {!detail && !missing && !error && <LoadingLine>Loading…</LoadingLine>}

        {detail && team && (
          <div className={DETAIL_COLUMN}>
            <Section id="team-summary" title="Summary">
              <Facts look="columns">
                <Fact label="Owner">
                  <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <Person person={team.owner} withState={team.state !== 'active'} />
                    <OwnerStanding team={team} />
                  </span>
                </Fact>
                <Fact label="Created">
                  <Time value={team.created_at} />
                </Fact>
                <Fact label="Admins">
                  <span className="tabular-nums">{team.admin_count}</span>
                </Fact>
                <Fact label="Links">
                  <span className="tabular-nums">
                    {detail.invitations.open} open · {detail.invitations.claimed} claimed ·{' '}
                    {detail.invitations.expired} expired · {detail.invitations.revoked} revoked
                  </span>
                </Fact>
              </Facts>
            </Section>

            <Members team={team} detail={detail} />
            <JoinRequests detail={detail} waiting={team.pending_request_count} />

            <Section id="team-history" title="History">
              {events && events.length > 0 ? (
                <ul>
                  {events.map((event) => (
                    <li
                      key={event.id}
                      className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-border/60 py-2.5 text-sm leading-5 last:border-b-0"
                    >
                      <span className="font-medium text-foreground">
                        {personLabel(event.actor)}
                      </span>
                      <span className="min-w-0 flex-1 basis-48 text-foreground">
                        {describeTeamEvent(event)}
                      </span>
                      <Time value={event.created_at} className="text-xs text-muted" />
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState>Nothing recorded yet.</EmptyState>
              )}
              {nextBefore !== null && (
                <div className="pt-3">
                  <LoadMore loading={loadingMore} onClick={() => void showOlder(nextBefore)}>
                    Show older
                  </LoadMore>
                </div>
              )}
            </Section>
          </div>
        )}
      </section>
    </div>
  );
}
