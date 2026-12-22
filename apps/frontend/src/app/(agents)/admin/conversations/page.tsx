'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { memo, Suspense, useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import {
  SLIDING_INDICATOR,
  SLIDING_STRIP,
  useSlidingIndicator,
} from '@/components/ui/useSlidingIndicator';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import {
  getAdminConversations,
  conversationHref,
  type AdminConversationMatch,
  type AdminConversationsPage,
} from '@/lib/api/adminConversations';
import { ActivityFilters } from './ActivityFilters';
import { queryFromSelection, selectionFromQuery, type ActivitySelection } from './filters';

import { useAccounts } from '../accountNames';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  NUMERIC,
  PAGE_HEAD,
  PAGE_STACK,
  TABLE_SCROLL,
  VIEW_TABS,
} from '../console';
import { RowRoom, useRowSteps } from '../rowSteps';
import { TurnResults } from '../runs/AllRuns';
import { RunStatus } from '../runs/RunStatus';
import { UserCell } from '../runs/UserCell';
import { SandboxResults } from '../sandboxes/SandboxResults';
import { AdminRequired, ago, BUTTON, ErrorNotice, timeTitle } from '../shared';
import { useCursorPages } from '../useCursorPages';

/**
 * The levels Activity lists, one selection at a time.
 *
 * A session is made of turns, so those levels share a turn selection.
 * Sandboxes show the current fleet.
 */
const LEVELS = [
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
  {
    key: 'sandboxes',
    label: 'Sandboxes',
    description:
      'Current sandboxes across users, including idle containers retained between turns.',
  },
] as const;

//: One level's tab: underlined when it is the level shown. The levels are
//: toggle buttons, so the underline follows `aria-pressed`. One rule slides
//: between them (`useSlidingIndicator`); the tab draws its own until that is placed.
const LEVEL_TAB =
  'ui-focus-ring -mb-px inline-flex min-h-11 items-center rounded-sm border-b-2 border-transparent text-sm text-secondary transition-colors hover:text-foreground aria-pressed:border-accent aria-pressed:font-medium aria-pressed:text-foreground group-data-[sliding]/strip:aria-pressed:border-b-transparent';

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
        <div className="h-64 animate-pulse rounded-lg bg-surface-muted" />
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
  const active = LEVELS.find((item) => item.key === level) ?? LEVELS[2];
  // `denied` because the tabs are not drawn while it holds.
  const rule = useSlidingIndicator<HTMLDivElement>(level, denied);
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
        <div className={PAGE_HEAD}>
          <AdminPageHeader
            section="Activity"
            description="Explore sandboxes, sessions, and turns across users."
          />
        </div>
        <AdminNavigation current="activity" />

        {/* What a row stands for, as tabs. The level's description is their
            tooltip, not a paragraph. */}
        <h2 className="sr-only">{active.label}</h2>
        <div
          ref={rule.strip}
          role="group"
          aria-label="Level"
          title={active.description}
          className={`${VIEW_TABS} ${SLIDING_STRIP}`}
        >
          {LEVELS.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={item.key === level}
              onClick={() => select((current) => ({ ...current, level: item.key }))}
              className={LEVEL_TAB}
            >
              {item.label}
            </button>
          ))}
          <span
            ref={rule.indicator}
            aria-hidden="true"
            className={`${SLIDING_INDICATOR} -mt-0.5 h-0.5 bg-accent`}
          />
        </div>
        {/* Which turns match: one row of filters, for sessions and turns alike. */}
        {level !== 'sandboxes' && (
          <ActivityFilters view={view} select={select} loading={loading} note={selection} />
        )}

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
        <p role="status" className="text-sm text-muted">
          Loading sessions…
        </p>
      ) : (
        page && (
          <>
            {page.conversations.length === 0 ? (
              <p className="text-sm text-secondary">No sessions match these filters.</p>
            ) : (
              <ConversationsTable page={page} filters={filters} onUser={onUser} />
            )}
            {page.next_cursor && (
              <div className="flex">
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
    <div
      role="region"
      aria-label="Sessions table"
      tabIndex={0}
      className={`ui-focus-ring rounded-sm [container-type:inline-size] ${TABLE_SCROLL}`}
    >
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
    </div>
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
