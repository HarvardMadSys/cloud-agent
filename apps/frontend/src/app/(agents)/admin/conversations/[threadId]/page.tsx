'use client';

import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useMemo, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import {
  getAdminConversation,
  conversationQuery,
  type AdminConversationDetail,
} from '@/lib/api/adminConversations';
import type { AdminRunFilters } from '@/lib/api/adminRuns';

import { AdminNavigation } from '../../AdminNavigation';
import { CopyableId } from '../../CopyableId';
import { ADMIN_PAGE, AdminPageHeader } from '../../AdminPageHeader';
import {
  AdminRequired,
  BUTTON,
  CARD,
  ErrorNotice,
  RunState,
  Time,
  TimeWithUtc,
} from '../../shared';
import { useCursorPages } from '../../useCursorPages';
import { conversationLink } from '../filters';
import { AccountName } from '../../accountNames';

/**
 * The session's title when admin pages may show it: one its agent or owner
 * gave it. A title taken from the owner's prompt is not sent to admin pages,
 * so such a session is named by its repository rather than by its ID twice.
 */
function sessionHeading({ title, repo }: AdminConversationDetail['conversation']): string {
  return title ?? (repo ? `Session in ${repo}` : 'Scratch session');
}

export default function AdminConversationPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  return (
    <Suspense>
      <LinkedConversation key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

/** The selection a link brought: its window, each end with UTC on hover, then its other filters. */
function LinkedFilters({ filters }: { filters: AdminRunFilters | null }) {
  const rest = Object.entries(filters ?? {})
    .filter(([key]) => key !== 'since' && key !== 'until')
    .map(([key, value]) => `${key}: ${value}`);
  return (
    <p className="mt-1 break-words text-xs text-gray-500 dark:text-gray-400">
      {filters?.since && (
        <>
          Turns created <Time value={filters.since} /> – <Time value={filters.until} />
          {rest.length > 0 && ' · '}
        </>
      )}
      {rest.join(' · ')}
    </p>
  );
}

function LinkedConversation() {
  const { threadId } = useParams<{ threadId: string }>();
  const query = useSearchParams().toString();
  return <ConversationDetails key={`${threadId}:${query}`} threadId={threadId} query={query} />;
}

function ConversationDetails({ threadId, query }: { threadId: string; query: string }) {
  const linked = useMemo(() => conversationLink(query, false), [query]);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const first = useCallback(
    (signal: AbortSignal) => getAdminConversation(threadId, linked.filters ?? {}, signal),
    [threadId, linked],
  );
  const { page, loading, moreLoading, error, loadMore, reload } = useCursorPages({
    first,
    unreadable: linked.error,
    next: (cursor, _last, signal) =>
      getAdminConversation(threadId, { ...linked.filters, cursor }, signal),
    merge: (previous, next) => ({ ...next, turns: [...previous.turns, ...next.turns] }),
    onDenied,
  });

  if (denied) return <AdminRequired />;
  const context = conversationQuery(linked.filters ?? {});
  const conversation = page?.conversation;
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="Session details"
          description="Inspect session activity, agent turns, and resource usage."
        />
        <AdminNavigation current="activity" />
        <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
          <Link
            href={`/admin/activity${context}`}
            className="ui-focus-ring inline-flex min-h-11 items-center rounded-lg text-sm text-accent hover:underline"
          >
            ← All sessions
          </Link>
          <button
            type="button"
            className={BUTTON}
            disabled={loading || Boolean(linked.error)}
            onClick={reload}
          >
            Refresh session
          </button>
        </div>
        {error && <ErrorNotice>{error}</ErrorNotice>}
        {loading && (
          <p role="status" className="mt-6 text-sm text-gray-500 dark:text-gray-400">
            Loading session…
          </p>
        )}
        {conversation && page && (
          <>
            <div className="mt-8 flex flex-wrap items-center gap-3">
              <h2 className="break-words text-xl font-semibold text-gray-900 dark:text-gray-50">
                {sessionHeading(conversation)}
              </h2>
              <RunState state={conversation.state} />
              {(conversation.deleted_at || conversation.archived_at) && (
                <span className="text-xs text-gray-500 dark:text-gray-400">
                  {conversation.deleted_at ? 'Deleted by user' : 'Archived'}
                </span>
              )}
            </div>
            <CopyableId value={conversation.thread_id} name="session ID" />
            {!conversation.title && (
              <p className="mt-1 text-xs text-muted">
                Admin pages do not show titles taken from the owner&apos;s prompt.
              </p>
            )}
            <dl className={`${CARD} mt-5 grid grid-cols-2 gap-5 p-5 text-sm lg:grid-cols-4`}>
              {[
                ['User', <AccountName key="user" id={conversation.user_id} />],
                ['Repository', conversation.repo ?? 'None (Scratch)'],
                ['Created', <TimeWithUtc key="created" value={conversation.created_at} />],
                [
                  'Last activity',
                  <TimeWithUtc key="last-activity" value={conversation.last_activity_at} />,
                ],
              ].map(([label, value]) => (
                <div key={String(label)} className="min-w-0">
                  <dt className="text-xs text-gray-500 dark:text-gray-400">{label}</dt>
                  <dd className="mt-1 break-words text-gray-800 dark:text-gray-200">{value}</dd>
                </div>
              ))}
            </dl>
            <h3 className="mt-8 text-lg font-semibold text-gray-900 dark:text-gray-50">
              Turns ({conversation.turn_count})
            </h3>
            <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
              Newest first. Open a turn to inspect its usage, resources and model requests.
            </p>
            {linked.linked && (
              <div className="mt-3 text-sm text-gray-600 dark:text-gray-300">
                <p>Showing the full session. Matching turns are marked for the selected filters.</p>
                <LinkedFilters filters={linked.filters} />
              </div>
            )}
            <div className={`${CARD} mt-4 overflow-x-auto`}>
              <table className="w-full min-w-[720px] text-left text-sm">
                <thead className="border-b border-gray-100 bg-gray-50/70 text-xs uppercase text-gray-500 dark:border-white/5 dark:bg-white/[0.02] dark:text-gray-400">
                  <tr>
                    {['Turn', 'Result', 'Agent / model', 'Tool calls', 'Created'].map((label) => (
                      <th key={label} className="px-5 py-3 font-medium">
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 dark:divide-white/5">
                  {page.turns.map((turn) => (
                    <tr
                      key={turn.id}
                      className="align-top hover:bg-gray-50/70 dark:hover:bg-white/[0.03]"
                    >
                      <th scope="row" className="px-5 py-4 font-normal">
                        <Link
                          href={`/admin/runs/${encodeURIComponent(turn.id)}${context}`}
                          className="font-medium text-crimson hover:underline dark:text-crimson-light"
                        >
                          Turn {turn.turn_no}
                        </Link>
                        <span className="mt-1 block font-mono text-xs text-gray-500 dark:text-gray-400">
                          {turn.id}
                        </span>
                        {linked.linked && (
                          <span className="mt-1 block text-xs text-gray-500 dark:text-gray-400">
                            {turn.matches_filters ? 'Matches filters' : 'Outside filters'}
                          </span>
                        )}
                        {turn.fork_source_job_id && (
                          <Link
                            href={`/admin/runs/${encodeURIComponent(turn.fork_source_job_id)}`}
                            className="mt-1 block text-xs text-crimson hover:underline dark:text-crimson-light"
                          >
                            Inherited · view original execution
                          </Link>
                        )}
                      </th>
                      <td className="px-5 py-4">
                        <RunState state={turn.state} />
                      </td>
                      <td className="px-5 py-4 text-gray-700 dark:text-gray-200">
                        {turn.runtime}
                        <span className="mt-1 block text-xs text-gray-500 dark:text-gray-400">
                          {turn.model}
                        </span>
                      </td>
                      <td className="px-5 py-4 tabular-nums text-gray-700 dark:text-gray-200">
                        {turn.tool_calls}
                      </td>
                      <td className="whitespace-nowrap px-5 py-4 text-xs text-gray-500 dark:text-gray-400">
                        <Time value={turn.created_at} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {page.next_cursor && (
              <div className="mt-5 flex justify-center">
                <button
                  type="button"
                  className={BUTTON}
                  disabled={moreLoading}
                  onClick={() => void loadMore()}
                >
                  {moreLoading ? 'Loading…' : 'Load older turns'}
                </button>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
