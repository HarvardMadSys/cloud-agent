'use client';

// Admin → Users → Teams: every team on the platform, newest first.
//
// Read-only. Owners and admins manage their teams from Settings; this view is
// for answering "which teams are there, and who is in them" across all of
// them, deleted teams included. An active team whose owner can no longer use
// Agent says so by the owner. A team's member count opens its members in
// the People view. The search and the state shown stay in the address bar, as
// People's filters do, so Back from a team, a reload or a link keeps them.

import Link from 'next/link';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';

import {
  listAdminTeams,
  personName,
  type AdminTeamStateFilter,
  type AdminTeamSummary,
} from '@/lib/api/adminTeams';
import { getErrorMessage } from '@/lib/utils/errors';

import { AccountName } from '../../accountNames';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../../AdminPageHeader';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  FILTER_ROW,
  NUMERIC,
  PAGE_HEAD,
  PAGE_STACK,
  QUICK_VIEW,
  Status,
  TABLE_SCROLL,
} from '../../console';
import { useQueryFilters } from '../filters';
import { UsersTabs } from '../UsersTabs';
import { cannotAct, OWNER_HINT, STANDING_LABELS } from './standing';
import { accessDenied, AdminRequired, BUTTON, ErrorNotice, INPUT, Time } from '../../shared';

const STATES: { key: AdminTeamStateFilter; label: string }[] = [
  { key: 'active', label: 'Active' },
  { key: 'deleted', label: 'Deleted' },
  { key: 'all', label: 'All' },
];

interface TeamFilters {
  q: string;
  state: AdminTeamStateFilter;
}

/** What a query asks for; a state the page does not offer reads as Active. */
function filtersFromQuery(query: string): TeamFilters {
  const params = new URLSearchParams(query);
  const state = STATES.find((item) => item.key === params.get('state'))?.key ?? 'active';
  return { q: (params.get('q') ?? '').trim().slice(0, 256), state };
}

/** The query for these filters, leaving out the defaults. */
function queryFromFilters({ q, state }: TeamFilters): string {
  const params = new URLSearchParams();
  if (q) params.set('q', q);
  if (state !== 'active') params.set('state', state);
  return params.toString();
}

/** What an empty list says. Under Active or Deleted, the other state may still hold teams. */
function nothingFound(state: AdminTeamStateFilter, query: string): string {
  const kind = state === 'all' ? '' : `${state} `;
  if (query) return `No ${kind}team matches “${query}”.`;
  return state === 'all' ? 'No teams yet.' : `No ${kind}teams.`;
}

/**
 * A team's owner, as every admin page names an account. An owner who cannot
 * use Agent, of a team still active, says why beside the name, in words with
 * a dot; the owner of a deleted team shows the account's own state.
 */
function Owner({ team }: { team: AdminTeamSummary }) {
  const owner = team.owner;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <AccountName
        id={owner.user_id}
        recorded={personName(owner) ?? owner.email}
        withState={team.state !== 'active'}
      />
      {team.state === 'active' && cannotAct(team.owner_standing) && (
        <span title={OWNER_HINT} className="shrink-0">
          <Status tone="warning">{STANDING_LABELS[team.owner_standing]}</Status>
        </span>
      )}
    </div>
  );
}

function AdminTeams() {
  const [{ q: query, state }, setFilters] = useQueryFilters(filtersFromQuery, queryFromFilters);
  const [draft, setDraft] = useState(query);
  const [teams, setTeams] = useState<AdminTeamSummary[] | null>(null);
  const [nextBefore, setNextBefore] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const request = useRef<AbortController | null>(null);

  const load = useCallback(
    async (before: string | null) => {
      request.current?.abort();
      const controller = new AbortController();
      request.current = controller;
      setError(null);
      if (before === null) {
        // A cursor belongs to the list it came from; a new first page drops it.
        setTeams(null);
        setNextBefore(null);
      } else {
        setLoadingMore(true);
      }
      try {
        const page = await listAdminTeams({ q: query, state, before }, controller.signal);
        if (controller.signal.aborted) return;
        setTeams((current) => (before === null ? page.teams : [...(current ?? []), ...page.teams]));
        setNextBefore(page.next_before);
      } catch (cause) {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) setDenied(true);
        else setError(getErrorMessage(cause));
        if (before === null) setTeams([]);
      } finally {
        if (!controller.signal.aborted) setLoadingMore(false);
      }
    },
    [query, state],
  );

  useEffect(() => {
    void load(null);
    return () => request.current?.abort();
  }, [load]);

  // A search the address bar brings (Back, Forward, a link) shows in the box.
  useEffect(() => {
    setDraft((current) => (current.trim() === query ? current : query));
  }, [query]);

  if (denied) return <AdminRequired />;

  return (
    // The list is drawn on the page, so the page is the surface a card used to be.
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <div className={PAGE_HEAD}>
          <div className="min-w-0 flex-1 basis-80">
            <AdminPageHeader
              section="Users"
              description="Every team on the platform, who is in it, and what changed."
              details="Owners and admins manage their teams from Settings."
            />
          </div>
        </div>
        <AdminNavigation current="users" />
        <UsersTabs current="teams" />

        <div className={`${FILTER_ROW} gap-x-4`}>
          <form
            role="search"
            className="flex min-w-0 flex-1 basis-64 gap-2 sm:max-w-md"
            onSubmit={(event) => {
              event.preventDefault();
              const q = draft.trim();
              setFilters((current) => ({ ...current, q }));
            }}
          >
            <label className="sr-only" htmlFor="admin-team-search">
              Search teams
            </label>
            <input
              id="admin-team-search"
              type="search"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="Team name, team id or member user id"
              maxLength={256}
              className={`${INPUT} h-9`}
            />
            <button type="submit" className={`${BUTTON} h-9`}>
              Search
            </button>
          </form>
          <div role="group" aria-label="Show" className="flex flex-wrap gap-0.5">
            {STATES.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={item.key === state}
                onClick={() => setFilters((current) => ({ ...current, state: item.key }))}
                className={`ui-focus-ring ${QUICK_VIEW}`}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        {error && (
          <ErrorNotice>
            {error}{' '}
            <button type="button" className="font-medium underline" onClick={() => void load(null)}>
              Retry
            </button>
          </ErrorNotice>
        )}

        {teams === null ? (
          <p role="status" className="text-sm text-muted">
            Loading…
          </p>
        ) : teams.length === 0 ? (
          !error && <p className="text-sm text-secondary">{nothingFound(state, query)}</p>
        ) : (
          <div className={TABLE_SCROLL}>
            <table className={`${DATA_TABLE} min-w-[720px]`}>
              <thead>
                <tr>
                  <th scope="col" className={DATA_TH}>
                    Team
                  </th>
                  <th scope="col" className={DATA_TH}>
                    Owner
                  </th>
                  <th scope="col" className={`${DATA_TH} text-right`}>
                    Members
                  </th>
                  <th scope="col" className={`${DATA_TH} text-right`}>
                    Admins
                  </th>
                  <th scope="col" className={`${DATA_TH} text-right`}>
                    Waiting
                  </th>
                  <th scope="col" className={`${DATA_TH} text-right`}>
                    Created
                  </th>
                </tr>
              </thead>
              <tbody>
                {teams.map((team) => (
                  <tr key={team.id} className={DATA_ROW}>
                    <td className={DATA_TD}>
                      <div className="flex flex-wrap items-center gap-x-3">
                        <Link
                          href={`/admin/users/teams/${encodeURIComponent(team.id)}`}
                          className="ui-focus-ring rounded font-medium text-foreground hover:underline"
                        >
                          {team.name}
                        </Link>
                        {team.state === 'deleted' && (
                          <span className="text-xs">
                            <Status tone="off">Deleted</Status>
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-xs text-muted">{team.id}</div>
                    </td>
                    <td className={DATA_TD}>
                      <Owner team={team} />
                    </td>
                    <td className={`${DATA_TD} ${NUMERIC}`}>
                      <Link
                        href={`/admin/users?team=${encodeURIComponent(team.id)}`}
                        aria-label={`${team.member_count} ${team.member_count === 1 ? 'member' : 'members'} of ${team.name}`}
                        className="ui-focus-ring rounded text-foreground hover:underline"
                      >
                        {team.member_count}
                      </Link>
                    </td>
                    <td className={`${DATA_TD} ${NUMERIC}`}>{team.admin_count}</td>
                    <td className={`${DATA_TD} ${NUMERIC}`}>{team.pending_request_count}</td>
                    <td className={`${DATA_TD} ${NUMERIC} whitespace-nowrap text-muted`}>
                      <Time value={team.created_at} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {teams !== null && nextBefore !== null && (
          <button
            type="button"
            disabled={loadingMore}
            onClick={() => void load(nextBefore)}
            className={`${BUTTON} self-start`}
          >
            {loadingMore ? 'Loading…' : 'Show more'}
          </button>
        )}
      </section>
    </div>
  );
}

export default function AdminTeamsPage() {
  return (
    <Suspense fallback={null}>
      <AdminTeams />
    </Suspense>
  );
}
