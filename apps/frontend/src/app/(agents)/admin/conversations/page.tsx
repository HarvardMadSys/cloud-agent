'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { memo, Suspense, useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { TabStrip } from '@/components/ui/TabStrip';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import {
  getAdminConversations,
  conversationHref,
  type AdminConversationMatch,
  type AdminConversationsPage,
} from '@/lib/api/adminConversations';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { Bone } from '@/components/ui/Bone';
import { PageHeader } from '@/components/ui/PageHeader';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';
import { ActivityFilters } from './ActivityFilters';
import {
  queryFromSelection,
  refreshedWindow,
  selectionFromQuery,
  type ActivitySelection,
} from './filters';

import { useAccounts } from '../accountNames';
import { useAdminView } from '../adminKept';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { sessions } from '../reads/activity';
import { Notice, PAGE_STACK } from '../console';
import { RowRoom, useRowSteps } from '../rowSteps';
import { TurnResults } from '../runs/AllRuns';
import { RunStatus } from '../runs/RunStatus';
import { UserCell } from '../runs/UserCell';
import { SandboxResults } from '../sandboxes/SandboxResults';
import { AdminRequired, ago, LoadMore, timeTitle } from '../shared';
import { useCursorPages } from '../useCursorPages';

/**
 * The levels Activity lists, one selection at a time.
 *
 * A session is made of turns, so those levels share a turn selection.
 * Sandboxes show the current fleet.
 */
const LEVELS = [
  {
    value: 'sessions',
    label: 'Sessions',
    description: 'Sessions with turns created in the selected window, newest matching turn first.',
  },
  {
    value: 'turns',
    label: 'Turns',
    description: 'Turns created in the selected window from every session, newest first.',
  },
  {
    value: 'sandboxes',
    label: 'Sandboxes',
    description:
      'Current sandboxes across users, including idle containers retained between turns.',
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
        <Bone className="h-64" />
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
  const { level, days, filters } = view;
  const [reading, setReading] = useState(!view.error);
  const [refreshKey, setRefreshKey] = useState(0);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  // A row's user narrows the list to that user, as the user filter does.
  const onUser = useCallback(
    (userId: string) =>
      select((current) => ({ ...current, filters: { ...current.filters, user_id: userId } })),
    [select],
  );
  const active = LEVELS.find((item) => item.value === level) ?? LEVELS[2];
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
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          oneLine
          title="Activity"
          description="Explore sandboxes, sessions, and turns across users."
        />
        <AdminNavigation current="activity" />

        {/* What a row stands for, as tabs. The level's description is their
            tooltip, not a paragraph. */}
        <h2 className="sr-only">{active.label}</h2>
        <TabStrip
          kind="pressed"
          label="Level"
          title={active.description}
          items={LEVELS}
          current={level}
          onChange={(next) => select((current) => ({ ...current, level: next }))}
        />
        {/* Which turns match: one row of filters, for sessions and turns alike. */}
        {level !== 'sandboxes' && (
          <ActivityFilters
            view={view}
            select={select}
            reading={reading}
            onRefresh={() => {
              select(refreshedWindow);
              setRefreshKey((value) => value + 1);
            }}
            note={selection}
          />
        )}

        {view.error ? (
          // A broken link has nothing to retry: the URL has to change.
          <Notice error>{view.error}</Notice>
        ) : level === 'sandboxes' ? (
          <SandboxResults onDenied={onDenied} />
        ) : level === 'sessions' ? (
          <SessionResults
            days={days}
            filters={filters}
            refreshKey={refreshKey}
            onReading={setReading}
            onDenied={onDenied}
            onUser={onUser}
          />
        ) : (
          <TurnResults
            days={days}
            filters={filters}
            refreshKey={refreshKey}
            onReading={setReading}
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
  days,
  filters,
  refreshKey,
  onReading,
  onDenied,
  onUser,
}: {
  /** The length of a window that ends now, or null for a linked one. */
  days: number | null;
  filters: AdminRunFilters;
  refreshKey: number;
  onReading: (reading: boolean) => void;
  onDenied: () => void;
  onUser: (userId: string) => void;
}) {
  const { page, loading, moreLoading, error, stale, loadMore, reload } = useCursorPages({
    first: useAdminView(sessions, days, filters),
    refreshKey,
    next: (cursor, last, signal) =>
      getAdminConversations({ ...filters, since: last.since, until: last.until, cursor }, signal),
    merge: (previous, next) => ({
      ...next,
      conversations: [...previous.conversations, ...next.conversations],
    }),
    onDenied,
    onReading,
  });

  return (
    <>
      {error && (
        <RetryNotice
          className="text-sm"
          message={stale ? `${error} The rows below are from the previous read.` : error}
          label="Retry"
          onRetry={page && !stale ? undefined : reload}
        />
      )}
      {loading ? (
        <LoadingLine>Loading sessions…</LoadingLine>
      ) : (
        page && (
          <>
            {page.conversations.length === 0 ? (
              <EmptyState>No sessions match these filters.</EmptyState>
            ) : (
              <ConversationsTable page={page} filters={filters} onUser={onUser} />
            )}
            {page.next_cursor && (
              <div className="flex">
                <LoadMore loading={moreLoading} onClick={() => void loadMore()}>
                  Load more sessions
                </LoadMore>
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
const NARROW_LINE = 'text-xs [@container(min-width:900px)]:hidden';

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
    <span className={`block truncate text-secondary ${className}`} title={text}>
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
  const drawn = useRowSteps(page.conversations.length);
  // Every row's user in one lookup, with the rows still to be drawn.
  useAccounts(page.conversations.map((conversation) => conversation.user_id));
  const now = Date.now();
  return (
    <TableScroll label="Sessions table" container>
      <table className={`${DATA_TABLE} min-w-[640px] table-fixed`}>
        <colgroup>
          <col />
          <col className="w-40" />
          <col className="w-28" />
          <col className={`w-60 ${WIDE_COLUMN}`} />
          <col className="w-16" />
          <col className="w-28" />
        </colgroup>
        <thead>
          <tr>
            {['Session', 'User', 'State', 'Latest agent / model', 'Turns', 'Last activity'].map(
              (label) => (
                <th
                  key={label}
                  scope="col"
                  className={`${DATA_TH} ${
                    label === 'Turns' || label === 'Last activity' ? 'text-right' : ''
                  } ${label === 'Latest agent / model' ? WIDE_CELL : ''}`}
                >
                  {label}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {page.conversations.map((conversation, index) => (
            <SessionRow
              key={conversation.thread_id}
              drawn={index < drawn}
              conversation={conversation}
              filters={filters}
              since={page.since}
              until={page.until}
              lastActivity={ago(conversation.last_activity_at, now)}
              onUser={onUser}
            />
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

function SessionRowView({
  drawn,
  conversation,
  filters,
  since,
  until,
  lastActivity,
  onUser,
}: {
  drawn: boolean;
  conversation: AdminConversationMatch;
  filters: AdminRunFilters;
  since: string;
  until: string;
  /** Said by the table, so that a row is drawn again when its words change and not otherwise. */
  lastActivity: string;
  onUser: (userId: string) => void;
}) {
  if (!drawn) {
    return (
      <tr className={DATA_ROW}>
        <RowRoom third={NARROW_LINE} />
      </tr>
    );
  }
  return (
    <tr className={DATA_ROW}>
      <th scope="row" className={`${DATA_TD} font-normal`}>
        <Link
          href={conversationHref(conversation.thread_id, { ...filters, since, until })}
          className="ui-focus-ring block truncate rounded-sm font-medium text-foreground hover:underline"
          title={conversation.thread_id}
        >
          {conversation.title ?? conversation.thread_id}
        </Link>
        {/* The repository is the session's second line, with what became of it. */}
        <span className="flex min-w-0 gap-2 text-xs text-secondary">
          <span className="min-w-0 truncate" title={conversation.repo ?? 'Scratch'}>
            {repoName(conversation.repo)}
          </span>
          {(conversation.deleted_at || conversation.archived_at) && (
            <span className="shrink-0">
              {conversation.deleted_at ? 'Deleted by user' : 'Archived'}
            </span>
          )}
        </span>
        <LatestAgent conversation={conversation} className={NARROW_LINE} />
      </th>
      <td className={DATA_TD}>
        <UserCell userId={conversation.user_id} filtered={filters.user_id} onUser={onUser} />
      </td>
      <td className={`${DATA_TD} overflow-hidden whitespace-nowrap`}>
        <RunStatus state={conversation.state} />
      </td>
      <td className={`${DATA_TD} ${WIDE_CELL}`}>
        <LatestAgent conversation={conversation} />
      </td>
      <td className={`${DATA_TD} ${NUMERIC}`}>{conversation.turn_count}</td>
      <td
        className={`${DATA_TD} ${NUMERIC} whitespace-nowrap text-muted`}
        title={timeTitle(conversation.last_activity_at)}
      >
        {lastActivity}
      </td>
    </tr>
  );
}

/** Memoized for `useRowSteps`: a step draws only the rows it adds. */
const SessionRow = memo(SessionRowView);
