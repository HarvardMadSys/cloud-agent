'use client';

import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useMemo, useState, type ReactNode } from 'react';

import { useAuth } from '@/components/providers';
import {
  getAdminConversation,
  conversationQuery,
  type AdminConversationDetail,
} from '@/lib/api/adminConversations';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import { PHONE_LINE } from '@/components/features/admin/list/listFolds';
import { ListArea } from '@/components/features/admin/list/ListHead';
import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from '@/components/features/admin/list/ListTable';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';
import { Fact, Facts } from '@/components/ui/Facts';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';

import { LoadMore } from '../../CursorList';
import { ReadNotice } from '../../ReadNotice';
import { useAdminView } from '../../adminKept';
import { AdminPage } from '../../AdminPage';
import { session } from '../../reads/activity';
import { DETAIL_COLUMN, DETAIL_LINK, FINE_PRINT, DetailLines } from '../../console';
import { SECTION_TEXT } from '../../runs/detail';
import { RunStatus } from '../../runs/RunStatus';
import { TurnWaiting } from '../../runs/TurnWaiting';
import { AdminRequired, number } from '../../shared';
import { Time, TimeWithUtc } from '../../Time';
import { WorkplaceFact } from '../../workplace';
import { useCursorPages } from '../../useCursorPages';
import { Age, Agent } from '../../activity/activityColumns';
import { conversationLink } from '../../activity/filters';
import { AccountName } from '../../accountNames';

/**
 * The task's title when admin pages may show it: one its agent or owner
 * gave it. A title taken from the owner's prompt is not sent to admin pages,
 * so such a task is named by where it works rather than by its ID twice.
 */
function taskHeading({
  title,
  repo,
  project_name,
}: AdminConversationDetail['conversation']): string {
  const place = project_name ?? repo;
  return title ?? (place ? `Task in ${place}` : 'Scratch task');
}

export default function AdminConversationPage() {
  const { state } = useAuth();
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
          Turns created <Time value={filters.since} /> to <Time value={filters.until} />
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
  const list = useCursorPages({
    name: 'admin:task:turns',
    first: useAdminView(session, threadId, linked.filters ?? {}),
    unreadable: linked.error,
    next: (cursor, _last, signal) =>
      getAdminConversation(threadId, { ...linked.filters, cursor }, signal),
    // Only the first page says what the newest turn waits for.
    merge: (previous, next) => ({
      ...next,
      turns: [...previous.turns, ...next.turns],
      wait: previous.wait,
    }),
    onDenied,
  });
  const { page, loading, reading, error, stale, retry, reload } = list;
  const context = conversationQuery(linked.filters ?? {});
  const columns = useMemo(() => turnColumns(context, linked.linked), [context, linked.linked]);

  if (denied) return <AdminRequired />;

  return (
    <AdminPage section="activity">
      <TaskHead
        back={<BackLink href={`/admin/activity${context}`}>Tasks</BackLink>}
        conversation={page?.conversation}
        latest={page?.turns[0]?.state}
        actions={
          <RefreshButton
            label="Refresh task"
            busy={reading || Boolean(linked.error)}
            onClick={reload}
          />
        }
      />
      <ReadNotice error={error} stale={stale} onRetry={retry} />
      {loading && <LoadingLine>Loading task…</LoadingLine>}
      {page && (
        <div className={DETAIL_COLUMN}>
          <NewestWaits page={page} context={context} />
          <TaskFacts conversation={page.conversation} />
          <Section
            id="task-turns-heading"
            title="Turns"
            ruled={false}
            actions={
              <span className="text-[13px] tabular-nums text-muted">
                {number(page.conversation.turn_count)}
              </span>
            }
          >
            {linked.linked && (
              <div className="mb-3">
                <p className={SECTION_TEXT}>Turns that match the filters are marked.</p>
                <LinkedFilters filters={linked.filters} />
              </div>
            )}
            <ListArea>
              <ListTable
                name="admin:task:turns"
                pages={list}
                label="Turns"
                what="turns"
                columns={columns}
                rows={page.turns}
                rowKey={(turn) => turn.id}
                loading={false}
                empty="No turns yet."
                more={<LoadMore list={list} what="turns" className="pt-3" />}
              />
            </ListArea>
          </Section>
        </div>
      )}
    </AdminPage>
  );
}

/** The task's name, state and ID; "Task" until it is read. */
function TaskHead({
  back,
  conversation,
  latest,
  actions,
}: {
  back: ReactNode;
  conversation: AdminConversationDetail['conversation'] | undefined;
  /** How its latest turn ended, which says how a task that rests stands. */
  latest: string | undefined;
  actions: ReactNode;
}) {
  return (
    <PageHeader
      back={back}
      title={conversation ? taskHeading(conversation) : 'Task'}
      about={
        conversation && !conversation.title
          ? 'Admin pages do not show titles taken from the owner’s prompt.'
          : undefined
      }
      actions={actions}
    >
      <DetailLines
        states={
          conversation && (
            <>
              <RunStatus
                state={conversation.state === 'idle' ? (latest ?? 'idle') : conversation.state}
              />
              {(conversation.deleted_at || conversation.archived_at) && (
                <span className="text-xs text-muted">
                  {conversation.deleted_at ? 'Deleted by user' : 'Archived'}
                </span>
              )}
            </>
          )
        }
        id={conversation?.thread_id}
        idName="task ID"
      />
    </PageHeader>
  );
}

/** Why the newest turn has not begun, as its own page says it. */
function NewestWaits({
  page: { wait, turns },
  context,
}: {
  page: AdminConversationDetail;
  context: string;
}) {
  const newest = turns[0];
  if (!wait || !newest) return null;
  return (
    <TurnWaiting
      wait={wait}
      run={newest}
      lead={
        <>
          <Link
            href={`/admin/runs/${encodeURIComponent(newest.id)}${context}`}
            className={DETAIL_LINK}
          >
            Turn {newest.turn_no}
          </Link>{' '}
          waits.{' '}
        </>
      }
    />
  );
}

/** Who owns the task, where it works and when it was used. */
function TaskFacts({ conversation }: { conversation: AdminConversationDetail['conversation'] }) {
  return (
    <Facts look="columns">
      <Fact label="User">
        <AccountName id={conversation.user_id} stacked />
      </Fact>
      <Fact label="Repository">
        <WorkplaceFact of={conversation} />
      </Fact>
      <Fact label="Created">
        <TimeWithUtc value={conversation.created_at} />
      </Fact>
      <Fact label="Last active">
        <TimeWithUtc value={conversation.last_activity_at} />
      </Fact>
    </Facts>
  );
}

type Turn = AdminConversationDetail['turns'][number];

/** The columns of a task's turns. `context` is the selection the page was opened with. */
function turnColumns(context: string, linked: boolean): ListColumn<Turn>[] {
  return [
    {
      key: 'turn',
      label: 'Turn',
      bones: ['w-14'],
      cell: (turn) => (
        <>
          <RowName href={`/admin/runs/${encodeURIComponent(turn.id)}${context}`}>
            Turn {turn.turn_no}
          </RowName>
          <RowLine className="truncate">
            <span title={turn.id} className="font-mono">
              {turn.id}
            </span>
          </RowLine>
          {linked ? (
            <RowLine className={turn.matches_filters ? '!text-foreground' : ''}>
              {turn.matches_filters ? 'Matches filters' : 'Outside filters'}
            </RowLine>
          ) : null}
          {turn.fork_source_job_id ? (
            <Link
              href={`/admin/runs/${encodeURIComponent(turn.fork_source_job_id)}`}
              title="This task is a fork. The turn ran in the task it was forked from."
              className={`mt-0.5 block w-fit text-xs leading-4 ${DETAIL_LINK} [@media(pointer:coarse)]:-mb-2.5 [@media(pointer:coarse)]:py-3.5`}
            >
              Ran in the original task
            </Link>
          ) : null}
          <span className={`mt-1 ${PHONE_LINE}`}>
            <RunStatus state={turn.state} />
          </span>
        </>
      ),
    },
    {
      key: 'result',
      label: 'Result',
      folds: 'phone',
      width: 'w-[16%]',
      cell: (turn) => <RunStatus state={turn.state} />,
    },
    {
      key: 'agent',
      label: 'Agent',
      folds: 'phone',
      width: 'w-[24%]',
      bones: ['w-20', 'w-16'],
      cell: (turn) => <Agent runtime={turn.runtime} model={turn.model} />,
    },
    {
      key: 'tools',
      label: 'Tool calls',
      folds: 'phone',
      end: true,
      width: 'w-[16%]',
      bones: ['w-6'],
      cell: (turn) => number(turn.tool_calls),
    },
    {
      key: 'created',
      label: 'Created',
      end: true,
      width: 'w-[18%] list-phone:w-[30%]',
      cell: (turn) => <Age at={turn.created_at} />,
    },
  ];
}
