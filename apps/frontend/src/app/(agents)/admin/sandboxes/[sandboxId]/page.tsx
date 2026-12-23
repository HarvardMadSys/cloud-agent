'use client';

import { StatusText } from '@/components/ui/StatusText';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useMemo } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useConfirm } from '@/components/ui/useConfirm';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { DETAIL_COLUMN, Notice, PAGE_STACK, DetailLines } from '../../console';
import { useServerNames } from '../../serverNames';
import { ADMIN_CONFIRM, AdminRequired, BUTTON } from '../../shared';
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

  const { confirm, confirmation } = useConfirm(ADMIN_CONFIRM);
  const requestDeletion = deletionRequest(
    page,
    {
      sandbox,
      memberCount,
      forceDelete,
      deleteBlocked,
      discardBlocked,
      deletionRetryExhausted,
    },
    confirm,
  );

  const events = useMemo(() => orderedEvents(trajectory?.events ?? []), [trajectory?.events]);

  if (denied) return <AdminRequired />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      {confirmation}
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          back={<BackLink href="/admin/sandboxes">All sandboxes</BackLink>}
          title={sandbox ? (sandbox.title ?? sandbox.id) : 'Sandbox'}
          actions={
            <>
              <Link
                href={`/admin/audit?${new URLSearchParams({ target_type: 'sandbox', target_id: sandboxId }).toString()}`}
                className="ui-focus-ring inline-flex min-h-8 items-center rounded px-2 text-sm text-secondary hover:text-foreground hover:underline [@media(pointer:coarse)]:min-h-11"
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
            </>
          }
        >
          <DetailLines
            states={
              sandbox && (
                <StatusText tone={sandbox.active_attempt_count > 0 ? 'info' : 'neutral'}>
                  {deletionComplete ? 'deleted' : sandbox.state.replaceAll('_', ' ')}
                </StatusText>
              )
            }
            id={sandbox?.id ?? sandboxId}
          />
        </PageHeader>
        <AdminNavigation current="sandboxes" />

        <div className="flex flex-col gap-3 empty:hidden">
          {loadError && <Notice error>{loadError}</Notice>}
          {actionError && <Notice error>{actionError}</Notice>}
          {loading && !trajectory && <LoadingLine>Loading sandbox trajectory…</LoadingLine>}
          {sandbox && <DeletionNotices sandbox={sandbox} />}
        </div>

        {trajectory && sandbox && (
          <div className={DETAIL_COLUMN}>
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
