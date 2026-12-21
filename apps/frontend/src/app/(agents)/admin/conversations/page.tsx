'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import {
  getAdminConversations,
  conversationHref,
  type AdminConversationMatch,
  type AdminConversationsPage,
} from '@/lib/api/adminConversations';
import { ActivityFilters } from './ActivityFilters';
import { queryFromSelection, selectionFromQuery, type ActivitySelection } from './filters';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import { TurnResults } from '../runs/AllRuns';
import { UserCell } from '../runs/UserCell';
import { SandboxResults } from '../sandboxes/SandboxResults';
import { AdminRequired, ago, BUTTON, CARD, ErrorNotice, RunState, timeTitle } from '../shared';
import { useCursorPages } from '../useCursorPages';

/**
 * The levels Activity lists, one selection at a time.
 *
 * A session is made of turns, so those levels share a turn selection.
 * Sandboxes show the current fleet.
 */
const LEVELS = [
  {
    key: 'sandboxes',
    label: 'Sandboxes',
    description:
      'Current sandboxes across users, including idle containers retained between turns.',
  },
  {
    key: 'sessions',
    label: 'Sessions',
    description: 'Sessions with turns created in the selected window, newest matching turn first.',
  },
  {
    key: 'turns',
    label: 'Turns',
    description: 'Turns created in the selected window from every session, newest first.',
  },
] as const;

export default function AdminConversationsPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  return (
    <Suspense fallback={<ConversationsSkeleton />}>
      <ConversationsList key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

type SelectionChange = (current: ActivitySelection) => ActivitySelection;

/**
 * The selection, read from the address bar and written back to it in place,
 * as People's filters are, so Back from a session or a turn, a reload or a
 * link opens the same rows. A query this page did not write (Back and Forward,
 * a link from Usage) replaces the selection; the one it wrote is on screen.
 */
function useActivitySelection(): [ActivitySelection, (change: SelectionChange) => void] {
  const query = useSearchParams().toString();
  const [selection, setSelection] = useState(() => selectionFromQuery(query));
  const written = useRef(query);
  const latest = useRef(selection);
  useEffect(() => {
    latest.current = selection;
  }, [selection]);
  useEffect(() => {
    if (query === written.current) return;
    written.current = query;
    setSelection(selectionFromQuery(query));
  }, [query]);
  const select = useCallback((change: SelectionChange) => {
    const next = change(latest.current);
    latest.current = next;
    // A broken link stays on screen, and in the address bar, until the address changes.
    if (!next.error) {
      const nextQuery = queryFromSelection(next);
      written.current = nextQuery;
      window.history.replaceState(null, '', nextQuery ? `?${nextQuery}` : window.location.pathname);
    }
    setSelection(next);
  }, []);
  return [selection, select];
}

function ConversationsSkeleton() {
  return (
    <div className="min-w-0 flex-1">
      <section className={ADMIN_PAGE}>
        <div className={`${CARD} mt-8 h-64 animate-pulse`} />
      </section>
    </div>
  );
}

function ConversationsList() {
  // A link from the usage page carries an absolute window and the identities
  // of the group it came from. It replaces the seven-day default and is kept
  // for as long as the admin stays on this selection. Sessions and turns are
  // two readings of one selection: switching level keeps every filter, the
  // window included.
  const [view, select] = useActivitySelection();
  const { level, filters } = view;
  const [loading, setLoading] = useState(!view.error);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  // A row's user narrows the list to that user, as the user filter does.
  const onUser = useCallback(
    (userId: string) =>
      select((current) => ({ ...current, filters: { ...current.filters, user_id: userId } })),
    [select],
  );
  const active = LEVELS.find((item) => item.key === level) ?? LEVELS[0];
  // The other identities a usage link arrived with. No control on this page
  // shows them, so they are stated here; the user filter shows its own.
  const selection = [
    filters.repo && `Repository: ${filters.repo}`,
    filters.runtime && `Agent: ${filters.runtime}`,
    filters.model && `Model: ${filters.model}`,
    filters.host && `Host: ${filters.host}`,
  ]
    .filter(Boolean)
    .join(' · ');

  if (denied) return <AdminRequired />;
  return (
    <div lang="en" className="min-w-0 flex-1">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="Activity"
          description="Explore sandboxes, sessions, and turns across users."
        />
        <AdminNavigation current="activity" />

        {/* One toolbar: what a row stands for on the left, which turns match on
            the right. The level's description is its tooltip, not a paragraph. */}
        <h2 className="sr-only">{active.label}</h2>
        <div className="ui-card mt-6 flex flex-wrap items-center gap-3 p-3">
          <div
            role="group"
            aria-label="Level"
            title={active.description}
            className="inline-flex max-w-full overflow-x-auto rounded-lg bg-surface-muted p-1"
          >
            {LEVELS.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={item.key === level}
                onClick={() => select((current) => ({ ...current, level: item.key }))}
                className={`ui-focus-ring min-h-11 shrink-0 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                  item.key === level
                    ? 'bg-surface text-foreground shadow-subtle'
                    : 'text-muted hover:bg-surface-hover hover:text-foreground'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>
          {level !== 'sandboxes' && selection && (
            <span
              className="min-w-0 truncate text-xs text-gray-500 dark:text-gray-400"
              title={selection}
            >
              {selection}
            </span>
          )}
          {level !== 'sandboxes' && (
            <ActivityFilters view={view} select={select} loading={loading} />
          )}
        </div>

        {view.error ? (
          // A broken link has nothing to retry: the URL has to change.
          <ErrorNotice>{view.error}</ErrorNotice>
        ) : level === 'sandboxes' ? (
          <SandboxResults onDenied={onDenied} />
        ) : level === 'sessions' ? (
          <SessionResults
            filters={filters}
            onLoading={setLoading}
            onDenied={onDenied}
            onUser={onUser}
          />
        ) : (
          <TurnResults
            filters={filters}
            onLoading={setLoading}
            onDenied={onDenied}
            onUser={onUser}
          />
        )}
      </section>
    </div>
  );
}

/** The session level: each session with a matching turn, newest matching turn first. */
function SessionResults({
  filters,
  onLoading,
  onDenied,
  onUser,
}: {
  filters: AdminRunFilters;
  onLoading: (loading: boolean) => void;
  onDenied: () => void;
  onUser: (userId: string) => void;
}) {
  const first = useCallback(
    (signal: AbortSignal) => getAdminConversations(filters, signal),
    [filters],
  );
  const { page, loading, moreLoading, error, loadMore, reload } = useCursorPages({
    first,
    next: (cursor, last, signal) =>
      getAdminConversations({ ...filters, since: last.since, until: last.until, cursor }, signal),
    merge: (previous, next) => ({
      ...next,
      conversations: [...previous.conversations, ...next.conversations],
    }),
    onDenied,
    onLoading,
  });

  return (
    <>
      {error && (
        <ErrorNotice>
          {error}
          {!page && (
            <button type="button" className="ml-3 underline" onClick={reload}>
              Retry
            </button>
          )}
        </ErrorNotice>
      )}
      {loading ? (
        <p role="status" className="mt-8 text-sm text-gray-500 dark:text-gray-400">
          Loading sessions…
        </p>
      ) : (
        page && (
          <>
            {page.conversations.length === 0 ? (
              <p className="mt-8 text-sm text-gray-500 dark:text-gray-400">
                No sessions match these filters.
              </p>
            ) : (
              <ConversationsTable page={page} filters={filters} onUser={onUser} />
            )}
            {page.next_cursor && (
              <div className="mt-5 flex justify-center">
                <button
                  type="button"
                  className={BUTTON}
                  disabled={moreLoading}
                  onClick={() => void loadMore()}
                >
                  {moreLoading ? 'Loading…' : 'Load more sessions'}
                </button>
              </div>
            )}
          </>
        )
      )}
    </>
  );
}

/** The repository's own name; the owner is the same for nearly every row. */
function repoName(repo: string | null): string {
  // A temporary workspace has no repository.
  if (repo === null) return 'Scratch';
  return repo.split('/').pop() || repo;
}

//: Whether the table has room for the latest agent and model in a column of
//: their own: it does from 900px. Below that, beside the task list on a screen
//: about 1,100px wide, they are a second line under the session's title, so no
//: column is cut off at the table's edge.
const WIDE_COLUMN = 'hidden [@container(min-width:900px)]:table-column';
const WIDE_CELL = 'hidden [@container(min-width:900px)]:table-cell';
const NARROW_LINE = 'mt-0.5 [@container(min-width:900px)]:hidden';

/** The agent and model of a session's latest turn, on one line, whole on hover. */
function LatestAgent({
  conversation,
  className = '',
}: {
  conversation: AdminConversationMatch;
  className?: string;
}) {
  const text = `${conversation.latest_runtime} · ${conversation.latest_model}`;
  return (
    <span
      className={`block truncate text-xs text-gray-500 dark:text-gray-400 ${className}`}
      title={text}
    >
      {text}
    </span>
  );
}

/**
 * One quiet line per session where the table is wide: its title and
 * repository, then who, how it stands, what ran last, how many turns and when.
 * Identifiers and exact times are one hover away rather than a line of their own.
 */
function ConversationsTable({
  page,
  filters,
  onUser,
}: {
  page: AdminConversationsPage;
  filters: AdminRunFilters;
  onUser: (userId: string) => void;
}) {
  const now = Date.now();
  return (
    <div
      role="region"
      aria-label="Sessions table"
      tabIndex={0}
      className="ui-card ui-focus-ring mt-4 overflow-x-auto [container-type:inline-size]"
    >
      <table className="w-full min-w-[640px] table-fixed text-left text-sm">
        <colgroup>
          <col />
          <col className="w-36" />
          <col className="w-24" />
          <col className={`w-56 ${WIDE_COLUMN}`} />
          <col className="w-16" />
          <col className="w-24" />
        </colgroup>
        <thead className="bg-surface-muted text-xs text-muted">
          <tr className="border-b border-border">
            {['Session', 'User', 'State', 'Latest agent / model', 'Turns', 'Last activity'].map(
              (label) => (
                <th
                  key={label}
                  className={`px-3 py-3 font-medium ${
                    label === 'Turns' || label === 'Last activity' ? 'text-right' : ''
                  } ${label === 'Latest agent / model' ? WIDE_CELL : ''}`}
                >
                  {label}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {page.conversations.map((conversation) => (
            <tr
              key={conversation.thread_id}
              className="transition-colors hover:bg-surface-hover/50"
            >
              <th scope="row" className="px-3 py-2.5 font-normal">
                <div className="flex min-w-0 items-baseline gap-2">
                  <Link
                    href={conversationHref(conversation.thread_id, {
                      ...filters,
                      since: page.since,
                      until: page.until,
                    })}
                    className="ui-focus-ring min-w-0 truncate rounded-sm font-medium text-foreground hover:underline"
                    title={conversation.thread_id}
                  >
                    {conversation.title ?? conversation.thread_id}
                  </Link>
                  {/* The repository gives way first, so a narrow table keeps titles. */}
                  <span
                    className="min-w-0 shrink-[4] truncate text-xs text-muted"
                    title={conversation.repo ?? 'Scratch'}
                  >
                    {repoName(conversation.repo)}
                  </span>
                  {(conversation.deleted_at || conversation.archived_at) && (
                    <span className="shrink-0 text-xs text-muted">
                      {conversation.deleted_at ? 'Deleted by user' : 'Archived'}
                    </span>
                  )}
                </div>
                <LatestAgent conversation={conversation} className={NARROW_LINE} />
              </th>
              <td className="px-3 py-2.5">
                <UserCell
                  userId={conversation.user_id}
                  filtered={filters.user_id}
                  onUser={onUser}
                />
              </td>
              <td className="px-3 py-2.5">
                <RunState state={conversation.state} quiet />
              </td>
              <td className={`px-3 py-2.5 ${WIDE_CELL}`}>
                <LatestAgent conversation={conversation} />
              </td>
              <td className="px-3 py-2.5 text-right tabular-nums text-gray-700 dark:text-gray-200">
                {conversation.turn_count}
              </td>
              <td
                className="whitespace-nowrap px-3 py-2.5 text-right text-xs text-gray-500 dark:text-gray-400"
                title={timeTitle(conversation.last_activity_at)}
              >
                {ago(conversation.last_activity_at, now)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
