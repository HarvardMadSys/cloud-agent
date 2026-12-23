'use client';

import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useMemo, useState, type ReactNode } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import {
  getAdminConversation,
  conversationQuery,
  type AdminConversationDetail,
} from '@/lib/api/adminConversations';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { useAdminView } from '../../adminKept';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { session } from '../../reads/activity';
import {
  DETAIL_COLUMN,
  DETAIL_LINK,
  EMPTY_VALUE,
  FINE_PRINT,
  Notice,
  PAGE_STACK,
  DetailLines,
} from '../../console';
import { SECTION_TEXT } from '../../runs/detail';
import { RunStatus } from '../../runs/RunStatus';
import { AdminRequired, BUTTON, LoadMore, Time, TimeWithUtc } from '../../shared';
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
    <p className={`break-words ${FINE_PRINT}`}>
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
  const { page, loading, reading, moreLoading, error, stale, loadMore, reload } = useCursorPages({
    first: useAdminView(session, threadId, linked.filters ?? {}),
    unreadable: linked.error,
    next: (cursor, _last, signal) =>
      getAdminConversation(threadId, { ...linked.filters, cursor }, signal),
    merge: (previous, next) => ({ ...next, turns: [...previous.turns, ...next.turns] }),
    onDenied,
  });

  if (denied) return <AdminRequired />;
  const context = conversationQuery(linked.filters ?? {});
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <SessionHead
          back={<BackLink href={`/admin/activity${context}`}>All sessions</BackLink>}
          conversation={page?.conversation}
          actions={
            <button
              type="button"
              className={BUTTON}
              disabled={reading || Boolean(linked.error)}
              onClick={reload}
            >
              Refresh session
            </button>
          }
        />
        <AdminNavigation current="activity" />
        {error && (
          <Notice error>
            {error}
            {stale && ' Couldn’t refresh; showing the previous read.'}
          </Notice>
        )}
        {loading && <LoadingLine>Loading session…</LoadingLine>}
        {page && (
          <div className={DETAIL_COLUMN}>
            <SessionFacts conversation={page.conversation} />
            <Section
              id="session-turns-heading"
              title={`Turns (${page.conversation.turn_count})`}
              description="Newest first. Open a turn to inspect its usage, resources, and model requests."
            >
              {linked.linked && (
                <div className="mb-3">
                  <p className={SECTION_TEXT}>
                    Showing the full session. Matching turns are marked for the selected filters.
                  </p>
                  <LinkedFilters filters={linked.filters} />
                </div>
              )}
              <TurnsTable turns={page.turns} context={context} linked={linked.linked} />
              {page.next_cursor && (
                <div className="mt-5 flex justify-center">
                  <LoadMore loading={moreLoading} onClick={() => void loadMore()}>
                    Load older turns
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

/** The session's name, state and ID; "Session details" until it is read. */
function SessionHead({
  back,
  conversation,
  actions,
}: {
  back: ReactNode;
  conversation: AdminConversationDetail['conversation'] | undefined;
  actions: ReactNode;
}) {
  return (
    <PageHeader
      back={back}
      title={conversation ? sessionHeading(conversation) : 'Session details'}
      description="Inspect session activity, agent turns, and resource usage."
      actions={actions}
    >
      <DetailLines
        states={
          conversation && (
            <>
              <RunStatus state={conversation.state} />
              {(conversation.deleted_at || conversation.archived_at) && (
                <span className="text-xs text-muted">
                  {conversation.deleted_at ? 'Deleted by user' : 'Archived'}
                </span>
              )}
            </>
          )
        }
        id={conversation?.thread_id}
        idName="session ID"
      >
        {conversation && !conversation.title && (
          <p className={`mt-1 ${FINE_PRINT}`}>
            Admin pages do not show titles taken from the owner’s prompt.
          </p>
        )}
      </DetailLines>
    </PageHeader>
  );
}

/** Who owns the session, where it works and when it was used. */
function SessionFacts({ conversation }: { conversation: AdminConversationDetail['conversation'] }) {
  return (
    <Facts look="columns">
      <Fact label="User">
        <AccountName id={conversation.user_id} />
      </Fact>
      <Fact label="Repository">
        {conversation.repo ?? <span className={EMPTY_VALUE}>None (Scratch)</span>}
      </Fact>
      <Fact label="Created">
        <TimeWithUtc value={conversation.created_at} />
      </Fact>
      <Fact label="Last activity">
        <TimeWithUtc value={conversation.last_activity_at} />
      </Fact>
    </Facts>
  );
}

const TURN_LINK = 'ui-focus-ring rounded-sm font-medium text-foreground hover:underline';

/** The session's turns, newest first: each opens its own page. */
function TurnsTable({
  turns,
  context,
  linked,
}: {
  turns: AdminConversationDetail['turns'];
  /** The selection the page was opened with, as a query a turn's link carries on. */
  context: string;
  linked: boolean;
}) {
  return (
    <TableScroll label="Turns table">
      <table className={`${DATA_TABLE} min-w-[720px]`}>
        <thead>
          <tr>
            {['Turn', 'Result', 'Agent / model', 'Tool calls', 'Created'].map((label) => (
              <th
                key={label}
                scope="col"
                className={`${DATA_TH} ${label === 'Tool calls' ? 'text-right' : ''}`}
              >
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {turns.map((turn) => (
            <tr key={turn.id} className={DATA_ROW}>
              <th scope="row" className={`${DATA_TD} font-normal`}>
                <Link
                  href={`/admin/runs/${encodeURIComponent(turn.id)}${context}`}
                  className={TURN_LINK}
                >
                  Turn {turn.turn_no}
                </Link>
                <span className="block break-all font-mono text-xs text-muted">{turn.id}</span>
                {linked && (
                  <span className="block text-xs text-secondary">
                    {turn.matches_filters ? 'Matches filters' : 'Outside filters'}
                  </span>
                )}
                {turn.fork_source_job_id && (
                  <Link
                    href={`/admin/runs/${encodeURIComponent(turn.fork_source_job_id)}`}
                    className={`block text-xs ${DETAIL_LINK}`}
                  >
                    Inherited · view original execution
                  </Link>
                )}
              </th>
              <td className={DATA_TD}>
                <RunStatus state={turn.state} />
              </td>
              <td className={DATA_TD}>
                {turn.runtime}
                <span className="block text-xs text-secondary">{turn.model}</span>
              </td>
              <td className={`${DATA_TD} ${NUMERIC}`}>{turn.tool_calls}</td>
              <td className={`${DATA_TD} whitespace-nowrap text-xs text-muted`}>
                <Time value={turn.created_at} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}
