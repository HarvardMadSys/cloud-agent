'use client';

import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useMemo } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';

import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../AdminPageHeader';
import { DETAIL_COLUMN, HEAD_ACTIONS, PAGE_HEAD, Status } from '../../console';
import { useServerNames } from '../../serverNames';
import { AdminRequired, BUTTON, ErrorNotice } from '../../shared';
import { isDeletionPending, observedAt } from '../sandboxActions';

import { DeleteSandboxSection } from './DeleteSandboxSection';
import { DeletionNotices } from './DeletionNotices';
import { deletionControls, deletionRequest } from './deletionRequest';
import { MemberSessions } from './MemberSessions';
import { SandboxFacts } from './SandboxFacts';
import { orderedEvents } from './trajectoryEvents';
import { TrajectorySection } from './TrajectorySection';
import { useDeletionPoll } from './useDeletionPoll';
import { useSandboxTrajectory } from './useSandboxTrajectory';

export default function AdminSandboxTrajectoryPage() {
  const { state } = useAuth();
  const params = useParams<{ sandboxId: string }>();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  const sandboxId = params?.sandboxId ?? '';
  return (
    <SandboxTrajectory key={`${state.user?.id ?? 'admin'}:${sandboxId}`} sandboxId={sandboxId} />
  );
}

function SandboxTrajectory({ sandboxId }: { sandboxId: string }) {
  const page = useSandboxTrajectory(sandboxId);
  const servers = useServerNames();
  const {
    trajectory,
    loading,
    loadingMore,
    deleting,
    loadError,
    actionError,
    setActionError,
    denied,
    setRevision,
    loadMore,
  } = page;

  const deletionState = trajectory?.sandbox.deletion_state ?? 'none';
  const deletionRetryExhausted = Boolean(trajectory?.sandbox.deletion_retry_exhausted_at);
  const deletionPending = isDeletionPending(trajectory?.sandbox);
  const deletionComplete = deletionState === 'deleted';

  useDeletionPoll(sandboxId, deletionPending, page);

  const sandbox = trajectory?.sandbox;
  const serverNow = observedAt(trajectory?.observed_at);
  const checkpoint = trajectory?.latest_checkpoint ?? null;
  const memberCount =
    trajectory?.member_history_count ?? trajectory?.members.length ?? sandbox?.member_count ?? 0;
  const { forceDelete, deleteBlocked, discardBlocked } = deletionControls(
    sandbox,
    serverNow,
    deletionPending,
    deletionComplete,
  );

  const requestDeletion = deletionRequest(page, {
    sandbox,
    memberCount,
    forceDelete,
    deleteBlocked,
    discardBlocked,
    deletionRetryExhausted,
  });

  const events = useMemo(() => orderedEvents(trajectory?.events ?? []), [trajectory?.events]);

  if (denied) return <AdminRequired />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <Link
          href="/admin/sandboxes"
          className="ui-focus-ring inline-flex min-h-11 items-center rounded text-sm text-secondary hover:text-foreground hover:underline"
        >
          ← All sandboxes
        </Link>
        <div className={PAGE_HEAD}>
          <header className="min-w-0">
            <h1 className="break-words text-[1.375rem] font-semibold leading-7 tracking-[-0.02em] text-foreground">
              {sandbox ? (sandbox.title ?? sandbox.id) : 'Sandbox'}
            </h1>
            <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm leading-5 text-foreground">
              {sandbox && (
                <Status tone={sandbox.active_attempt_count > 0 ? 'active' : 'off'}>
                  {deletionComplete ? 'deleted' : sandbox.state.replaceAll('_', ' ')}
                </Status>
              )}
              <span className="break-all font-mono text-xs text-muted">
                {sandbox?.id ?? sandboxId}
              </span>
            </p>
          </header>
          <div className={HEAD_ACTIONS}>
            <Link
              href={`/admin/audit?${new URLSearchParams({ target_type: 'sandbox', target_id: sandboxId }).toString()}`}
              className="ui-focus-ring inline-flex min-h-11 items-center rounded px-2 text-sm text-secondary hover:text-foreground hover:underline"
            >
              Audit history
            </Link>
            <button
              type="button"
              className={BUTTON}
              disabled={loading || deleting}
              onClick={() => {
                setActionError(null);
                setRevision((value) => value + 1);
              }}
            >
              Refresh trajectory
            </button>
          </div>
        </div>
        <AdminNavigation current="sandboxes" />

        <div className="mt-4 flex flex-col gap-3 [&>[role=alert]]:my-0">
          {loadError && <ErrorNotice>{loadError}</ErrorNotice>}
          {actionError && <ErrorNotice>{actionError}</ErrorNotice>}
          {loading && !trajectory && (
            <p role="status" className="text-sm text-muted">
              Loading sandbox trajectory…
            </p>
          )}
          {sandbox && <DeletionNotices sandbox={sandbox} />}
        </div>

        {trajectory && sandbox && (
          <div className={`mt-4 ${DETAIL_COLUMN}`}>
            <SandboxFacts
              sandbox={sandbox}
              memberCount={memberCount}
              checkpoint={checkpoint}
              servers={servers}
            />
            <MemberSessions
              members={trajectory.members}
              totalCount={trajectory.member_history_count}
              truncated={trajectory.member_history_truncated}
            />
            <TrajectorySection
              events={events}
              observedAt={trajectory.observed_at}
              more={Boolean(trajectory.next_cursor)}
              loadingMore={loadingMore}
              onLoadMore={() => void loadMore()}
            />
            <DeleteSandboxSection
              sandbox={sandbox}
              deleting={deleting}
              forceDelete={forceDelete}
              deleteBlocked={deleteBlocked}
              discardBlocked={discardBlocked}
              deletionComplete={deletionComplete}
              deletionRetryExhausted={deletionRetryExhausted}
              onDelete={requestDeletion}
            />
          </div>
        )}
      </section>
    </div>
  );
}
