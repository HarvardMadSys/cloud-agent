'use client';

// Admin → Users → Teams → one team: its members past and present, the
// requests waiting on its owner, its invitation links and its audit history.
// Read-only. Each person is named as every admin page names an account. A member
// who can no longer use Agent shows why in place of the plain membership, and
// an owner who cannot is said first.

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

import { AccountName } from '../../../accountNames';
import { AdminNavigation } from '../../../AdminNavigation';
import { describeTeamEvent } from '../describe';
import { cannotAct, OwnerNotice, OwnerStanding, StandingPill } from '../standing';
import { ADMIN_PAGE } from '../../../AdminPageHeader';
import { accessDenied, AdminRequired, BUTTON, CARD, ErrorNotice, Time } from '../../../shared';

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
      className="ui-focus-ring rounded text-xs text-accent hover:underline"
    >
      Show in People
    </Link>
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
  const active = detail?.members.filter((member) => member.state === 'active') ?? [];
  const departed = detail?.members.filter((member) => member.state !== 'active') ?? [];
  // The list holds the oldest requests only; the team's count is all of them.
  const requestsListed = detail?.join_requests.length ?? 0;
  const requestsWaiting = team?.pending_request_count ?? 0;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <header>
          <h1 className="text-[12px] font-medium uppercase tracking-[0.12em] text-secondary">
            <Link href="/admin/users/teams" className="hover:underline">
              Admin · Users · Teams
            </Link>
          </h1>
          <p className="text-lg font-semibold tracking-tight text-foreground">
            {team?.name ?? (missing ? 'Team not found' : 'Team')}
            {team?.state === 'deleted' && (
              <span className="ml-2 rounded-full bg-surface-muted px-2 py-0.5 align-middle text-xs font-normal text-muted">
                Deleted <Time value={team.deleted_at} />
              </span>
            )}
          </p>
          <p className="mt-0.5 font-mono text-[13px] text-secondary">{teamId}</p>
        </header>
        <AdminNavigation current="users" />
        <OwnerNotice detail={detail} />

        {error && (
          <div className="mt-6">
            <ErrorNotice>
              {error}{' '}
              <button type="button" className="font-medium underline" onClick={() => void load()}>
                Retry
              </button>
            </ErrorNotice>
          </div>
        )}
        {missing && <p className="mt-8 text-sm text-secondary">There is no team with this id.</p>}
        {!detail && !missing && !error && (
          <p role="status" className="mt-8 text-sm text-muted">
            Loading…
          </p>
        )}

        {detail && team && (
          <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <div className="min-w-0 space-y-6">
              <section aria-labelledby="team-members" className={`${CARD} overflow-x-auto`}>
                <div className="flex flex-wrap items-baseline justify-between gap-2 px-4 pt-4">
                  <h2 id="team-members" className="text-sm font-semibold text-foreground">
                    Members ({active.length})
                  </h2>
                  <ShowInPeople team={team} />
                </div>
                <table className="mt-2 w-full min-w-[560px] text-left text-sm">
                  <thead className="border-b border-border text-xs text-secondary">
                    <tr>
                      <th scope="col" className="px-4 py-2 font-medium">
                        Person
                      </th>
                      <th scope="col" className="px-4 py-2 font-medium">
                        Role
                      </th>
                      <th scope="col" className="px-4 py-2 font-medium">
                        Joined
                      </th>
                      <th scope="col" className="px-4 py-2 font-medium">
                        Status
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {[...active, ...departed].map((member) => (
                      <tr key={member.user_id}>
                        <td className="px-4 py-3">
                          <Person person={member} withState={member.state !== 'active'} />
                        </td>
                        <td className="px-4 py-3">{ROLE_LABELS[member.role]}</td>
                        <td className="px-4 py-3 text-xs text-muted">
                          <Time value={member.joined_at} />
                        </td>
                        <td className="px-4 py-3 text-xs">
                          <MemberStatus member={member} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {detail.departed_member_count > departed.length && (
                  <p className="px-4 py-3 text-xs text-secondary">
                    Showing the latest {departed.length} of {detail.departed_member_count} people
                    who left or were removed.
                  </p>
                )}
              </section>

              <section aria-labelledby="team-history" className={CARD}>
                <h2 id="team-history" className="px-4 pt-4 text-sm font-semibold text-foreground">
                  History
                </h2>
                {events && events.length > 0 ? (
                  <ul className="mt-2 divide-y divide-border">
                    {events.map((event) => (
                      <li
                        key={event.id}
                        className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-3 text-sm"
                      >
                        <span className="font-medium text-foreground">
                          {personLabel(event.actor)}
                        </span>
                        <span className="min-w-0 flex-1 text-foreground">
                          {describeTeamEvent(event)}
                        </span>
                        <Time value={event.created_at} className="text-xs text-muted" />
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="px-4 py-3 text-sm text-secondary">Nothing recorded yet.</p>
                )}
                {nextBefore !== null && (
                  <div className="px-4 pb-4">
                    <button
                      type="button"
                      disabled={loadingMore}
                      onClick={() => void showOlder(nextBefore)}
                      className={BUTTON}
                    >
                      {loadingMore ? 'Loading…' : 'Show older'}
                    </button>
                  </div>
                )}
              </section>
            </div>

            <div className="min-w-0 space-y-6">
              <section aria-labelledby="team-summary" className={`${CARD} p-4`}>
                <h2 id="team-summary" className="text-sm font-semibold text-foreground">
                  Summary
                </h2>
                <dl className="mt-3 grid grid-cols-[7rem_1fr] gap-x-3 gap-y-2 text-sm">
                  <dt className="text-secondary">Owner</dt>
                  <dd className="min-w-0 space-y-1">
                    <Person person={team.owner} withState={team.state !== 'active'} />
                    <OwnerStanding team={team} />
                  </dd>
                  <dt className="text-secondary">Created</dt>
                  <dd>
                    <Time value={team.created_at} />
                  </dd>
                  <dt className="text-secondary">Admins</dt>
                  <dd className="tabular-nums">{team.admin_count}</dd>
                  <dt className="text-secondary">Links</dt>
                  <dd className="text-xs text-secondary">
                    {detail.invitations.open} open · {detail.invitations.claimed} claimed ·{' '}
                    {detail.invitations.expired} expired · {detail.invitations.revoked} revoked
                  </dd>
                </dl>
              </section>

              <section aria-labelledby="team-requests" className={CARD}>
                <h2 id="team-requests" className="px-4 pt-4 text-sm font-semibold text-foreground">
                  Waiting to join ({requestsWaiting})
                </h2>
                {detail.join_requests.length ? (
                  <ul className="mt-2 divide-y divide-border">
                    {detail.join_requests.map((request) => (
                      <li key={request.id} className="px-4 py-3 text-sm">
                        <Person person={request} />
                        <p className="mt-1 text-xs text-muted">
                          Asked <Time value={request.created_at} /> · expires{' '}
                          <Time value={request.expires_at} />
                        </p>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="px-4 py-3 text-sm text-secondary">No open requests.</p>
                )}
                {requestsListed > 0 && requestsWaiting > requestsListed && (
                  <p className="px-4 pb-4 text-xs text-secondary">
                    Showing the oldest {requestsListed} of {requestsWaiting}.
                  </p>
                )}
              </section>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
