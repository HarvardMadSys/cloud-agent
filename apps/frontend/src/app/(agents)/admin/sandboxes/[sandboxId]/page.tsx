'use client';

import { useParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { clockTime } from '@/components/features/admin/dates';
import { useAuth } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { BackLink } from '@/components/ui/BackLink';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { IconButton } from '@/components/ui/IconButton';
import { MoreIcon } from '@/components/ui/icons';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { RowMenu } from '@/components/ui/RowMenu';
import { StatusText } from '@/components/ui/StatusText';
import type { AdminSandbox, AdminSandboxHistory } from '@/lib/api/adminSandboxes';
import { useLiveClock } from '@/lib/liveClock';

import { useAdminView } from '../../adminKept';
import { AdminPage } from '../../AdminPage';
import { DETAIL_COLUMN, DetailLines } from '../../console';
import { ReadNotice } from '../../ReadNotice';
import { listedSandbox, sandboxDetail, sandboxHistory } from '../../reads/sandboxes';
import { useHostServers } from '../../serverNames';
import { AdminRequired, Time } from '../../shared';
import { UNTITLED } from '../../taskTitle';
import { useAdminRead } from '../../useAdminRead';
import { useReadPoll } from '../../useReadPoll';
import { silentFor } from '../liveReadings';
import type { SandboxObservation } from '../present';
import { SandboxActionDialog, type SandboxAsk } from '../SandboxActionDialog';
import { isDeletionPending } from '../sandboxActions';
import { DeletionAttempts, SandboxDeletionNotes } from '../SandboxDeletionNotes';
import { canStop, sandboxMenu } from '../sandboxMenu';
import { sandboxState } from '../SandboxState';
import { REFRESH_MS } from '../useSandboxInventory';
import { orderedEvents } from './historyEvents';
import { HistoryFrame, HistorySection } from './HistorySection';
import { SandboxFacts } from './SandboxFacts';
import { SandboxNotes } from './SandboxNotes';
import { SandboxNow } from './SandboxNow';
import { SandboxTasks } from './SandboxTasks';
import { useDeletionPoll } from './useDeletionPoll';
import { useSandboxHistory } from './useSandboxHistory';

export default function AdminSandboxPage() {
  const { state } = useAuth();
  const params = useParams<{ sandboxId: string }>();
  const sandboxId = params?.sandboxId ?? '';
  return (
    <Suspense fallback={null}>
      <SandboxView key={`${state.user?.id ?? 'admin'}:${sandboxId}`} sandboxId={sandboxId} />
    </Suspense>
  );
}

/** The sandbox as it is now, read every 30 seconds: its readings, and its deletion's attempts. */
function useSandboxNow(sandboxId: string, onDenied: () => void) {
  const read = useAdminRead(useAdminView(sandboxDetail, sandboxId), 0, onDenied);
  return { ...read, retry: useReadPoll(read, REFRESH_MS) };
}

type Now = ReturnType<typeof useSandboxNow>;
type Detail = Now['data'];

/** Whether the server no longer has it. Nothing kept of it is shown then, now or later. */
function useGone(sandboxId: string, page: ReturnType<typeof useSandboxHistory>, now: Now) {
  const account = useSignedInAccount();
  const gone = page.gone || now.gone;
  // To forget a read that is under way would send it again.
  const over = gone && !page.loading && !now.loading;
  useEffect(() => {
    if (!over) return;
    sandboxHistory.forget(account, sandboxId);
    sandboxDetail.forget(account, sandboxId);
  }, [over, account, sandboxId]);
  return gone;
}

/** The newer of the two reads. The history's has no age by this page's clock, so no readings. */
function newest(history: AdminSandboxHistory | null, detail: Detail): SandboxObservation | null {
  if (detail && !(Date.parse(history?.observed_at ?? '') > Date.parse(detail.observed_at)))
    return {
      sandbox: detail.sandbox,
      observedAtMs: detail.observedAtMs,
      serverObservedAt: detail.observed_at,
    };
  if (!history) return null;
  const { resource_usage, host_last_heartbeat_at } = detail?.sandbox ?? {
    resource_usage: null,
    host_last_heartbeat_at: history.sandbox.host_last_heartbeat_at,
  };
  return {
    sandbox: { ...history.sandbox, resource_usage, host_last_heartbeat_at },
    observedAtMs: detail?.observedAtMs ?? performance.now(),
    serverObservedAt: detail?.observed_at ?? history.observed_at,
  };
}

/**
 * Whether the page can be drawn without anything moving later: the attempts of a deletion, which
 * only the second read has, stand over the history.
 */
const settled = ({ data, error }: Now, sandbox: AdminSandbox) =>
  sandbox.deletion_state === 'none' || data !== null || error !== null;

/** The last state that is known, and beside it since when the server has said nothing new. */
function HeadState({ observation }: { observation: SandboxObservation }) {
  const { sandbox } = observation;
  const silent = useLiveClock((nowMs) => silentFor(observation, nowMs) !== null);
  const { label, tone } = sandboxState(sandbox);
  const answered = sandbox.host_last_heartbeat_at;
  return (
    <>
      <StatusText tone={tone}>{label}</StatusText>
      {silent ? (
        <StatusText tone="warning">
          {answered ? (
            <span>
              Server silent since <Time value={answered}>{clockTime(answered)}</Time>
            </span>
          ) : (
            'Server has never answered'
          )}
        </StatusText>
      ) : null}
    </>
  );
}

function HeadActions({
  sandbox,
  listed,
  busy,
  onAsk,
  onRefresh,
}: {
  /** Not there until it is read. */
  sandbox: AdminSandbox | undefined;
  /** What a list said of it, for the buttons to have their places until then. */
  listed: AdminSandbox | null;
  busy: boolean;
  onAsk: (ask: SandboxAsk) => void;
  onRefresh: () => void;
}) {
  const likely = sandbox ?? listed;
  const withStop = likely !== null && canStop(likely);
  const stop = ({ id, title }: AdminSandbox) =>
    onAsk({ kind: 'stop', targets: [{ id, title: title ?? null }] });
  return (
    <>
      {withStop ? (
        <Button disabled={!sandbox} onClick={() => sandbox && stop(sandbox)}>
          Stop
        </Button>
      ) : null}
      <RefreshButton
        label="Refresh"
        busy={busy}
        onClick={onRefresh}
        // First in its line under the title on a phone, it starts where the title does.
        className={withStop ? '' : 'max-[480px]:-ml-2 max-[480px]:[@media(pointer:coarse)]:-ml-3.5'}
      />
      {sandbox ? (
        <RowMenu
          label="More actions"
          items={sandboxMenu(sandbox, onAsk, { withStop: false })}
          width={208}
        />
      ) : listed ? (
        // On a phone it brings the actions under the title.
        <IconButton label="More actions" disabled className="ui-ghost-end">
          <MoreIcon />
        </IconButton>
      ) : null}
    </>
  );
}

/**
 * The sandbox's name, state and ID. A name takes one line or several, so the ID and the actions
 * come with it, and nothing moves. The name may be a list's; the state is what the page has read.
 */
function SandboxHead({
  sandboxId,
  observation,
  listed,
  failed,
  ...actions
}: {
  sandboxId: string;
  observation: SandboxObservation | null;
  /** Whether it could not be read. */
  failed: boolean;
} & Omit<Parameters<typeof HeadActions>[0], 'sandbox'>) {
  const sandbox = observation?.sandbox;
  const named = sandbox ?? listed;
  const whole = named !== null || failed;
  let states: ReactNode = null;
  if (observation) states = <HeadState observation={observation} />;
  else if (!failed)
    states = (
      <span aria-hidden="true" className="flex h-5 items-center">
        <Bone className="h-2.5 w-20" />
      </span>
    );
  return (
    <PageHeader
      back={<BackLink href="/admin/sandboxes">Sandboxes</BackLink>}
      title={named ? (named.title ?? UNTITLED) : 'Sandbox'}
      actions={whole ? <HeadActions {...{ sandbox, listed }} {...actions} /> : null}
    >
      <DetailLines states={states} id={whole ? sandboxId : undefined} idName="sandbox ID" />
    </PageHeader>
  );
}

/** What a list said of the sandbox. It stands until the page has read it, or could not. */
function useListed(sandboxId: string, unread: boolean) {
  const account = useSignedInAccount();
  const [listed] = useState(() => listedSandbox(account, sandboxId)?.sandbox ?? null);
  // For good: a later read that is under way does not bring it back.
  const [failed, setFailed] = useState(false);
  if (unread && !failed) setFailed(true);
  return { listed: failed ? null : listed, failed };
}

/** What could not be read, and the way to read it again. */
function Unread({
  gone,
  following,
  page: { loadError, stale, retry },
  now,
}: {
  gone: boolean;
  /** A deletion under way is read again by itself. */
  following: boolean;
  page: ReturnType<typeof useSandboxHistory>;
  now: Now;
}) {
  if (gone) {
    const both = () => {
      retry();
      now.retry();
    };
    return <ReadNotice error="Sandbox not found." onRetry={both} />;
  }
  if (loadError !== null)
    return <ReadNotice error={loadError} stale={stale} onRetry={following ? undefined : retry} />;
  return <ReadNotice error={now.error} stale={now.stale} what="readings" onRetry={now.retry} />;
}

/** What has to be known about the state, and about a deletion of it. */
function StateNotes({
  observation,
  servers,
  history,
  onAsk,
}: {
  observation: SandboxObservation;
  servers: ReturnType<typeof useHostServers>;
  history: AdminSandboxHistory;
  onAsk: (ask: SandboxAsk) => void;
}) {
  const { sandbox } = observation;
  return (
    <>
      <SandboxNotes
        observation={observation}
        server={servers.get(sandbox.host)?.name ?? sandbox.host}
        checkpoint={history.latest_checkpoint ?? null}
        onAsk={onAsk}
      />
      <SandboxDeletionNotes
        sandbox={sandbox}
        deletionComplete={sandbox.deletion_state === 'deleted'}
        onResume={() =>
          onAsk({
            kind: 'delete',
            targets: [{ id: sandbox.id, title: sandbox.title ?? null }],
            resume: true,
          })
        }
      />
    </>
  );
}

function Sections({
  observation,
  history,
  detail,
  servers,
  list,
}: {
  observation: SandboxObservation;
  history: AdminSandboxHistory;
  detail: Detail;
  servers: ReturnType<typeof useHostServers>;
  list: ReturnType<typeof useSandboxHistory>;
}) {
  const events = useMemo(() => orderedEvents(history.events), [history.events]);
  const attempts = detail?.deletion_attempts ?? [];
  const deleted = observation.sandbox.deletion_state === 'deleted';
  return (
    <div className={DETAIL_COLUMN}>
      {deleted ? null : <SandboxNow observation={observation} />}
      <SandboxFacts
        observation={observation}
        taskCount={history.member_history_count ?? history.members.length}
        checkpoint={history.latest_checkpoint}
        servers={servers}
      />
      <SandboxTasks
        members={history.members}
        now={detail?.members ?? null}
        totalCount={history.member_history_count}
        deleted={deleted}
        truncated={history.member_history_truncated}
      />
      {attempts.length > 0 ? <DeletionAttempts attempts={attempts} /> : null}
      <HistorySection
        sandboxId={history.sandbox.id}
        events={events}
        observedAt={history.observed_at}
        list={list}
      />
    </div>
  );
}

/** In the place of a history that could not be read: what the audit log has is still in reach. */
function UnreadHistory({ sandboxId, unread }: { sandboxId: string; unread: boolean }) {
  if (!unread) return null;
  return (
    <HistoryFrame sandboxId={sandboxId}>
      <EmptyState>It could not be read.</EmptyState>
    </HistoryFrame>
  );
}

function SandboxView({ sandboxId }: { sandboxId: string }) {
  const page = useSandboxHistory(sandboxId);
  const { history, loading, loadError, retry, denied, setDenied, setRevision } = page;
  const onDenied = useCallback(() => setDenied(true), [setDenied]);
  const now = useSandboxNow(sandboxId, onDenied);
  const servers = useHostServers();
  const [ask, setAsk] = useState<SandboxAsk | null>(null);
  const gone = useGone(sandboxId, page, now);
  const known = useListed(sandboxId, gone || (loadError !== null && now.error !== null));
  const observation = useMemo(
    () => (gone ? null : newest(history, now.data)),
    [gone, history, now.data],
  );
  const deletionPending = isDeletionPending(observation?.sandbox);
  useDeletionPoll(sandboxId, deletionPending, page);

  if (denied) return <AdminRequired />;

  const shown = observation && settled(now, observation.sandbox) ? history : null;
  return (
    <AdminPage section="sandboxes">
      <SandboxHead
        sandboxId={sandboxId}
        observation={observation}
        {...known}
        busy={loading || now.loading}
        onAsk={setAsk}
        onRefresh={() => {
          setRevision((value) => value + 1);
          now.retry();
        }}
      />

      <div className="flex flex-col gap-3 empty:hidden">
        <Unread {...{ gone, page, now }} following={deletionPending} />
        {!gone && (loading || history) && !shown ? (
          <LoadingLine>Loading the sandbox…</LoadingLine>
        ) : null}
        {shown && observation ? (
          <StateNotes {...{ observation, servers }} history={shown} onAsk={setAsk} />
        ) : null}
      </div>

      {shown && observation ? (
        <Sections {...{ observation, servers }} history={shown} detail={now.data} list={page} />
      ) : null}
      <UnreadHistory sandboxId={sandboxId} unread={gone || page.unread} />
      {ask && !gone ? (
        <SandboxActionDialog
          ask={ask}
          onDenied={onDenied}
          onDone={() => {
            retry();
            now.retry();
          }}
          onClose={() => setAsk(null)}
        />
      ) : null}
    </AdminPage>
  );
}
