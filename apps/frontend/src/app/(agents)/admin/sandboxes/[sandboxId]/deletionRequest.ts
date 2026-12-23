import type { ConfirmQuestion } from '@/components/ui/useConfirm';
import { deleteAdminSandbox, type AdminSandbox } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { sandboxQuestion } from '../actionLabels';
import {
  deleteBlockedReason,
  deletionBusyReason,
  discardBlockedReason,
  discardConfirmation,
  givesUpArchive,
  idleBlockedReason,
  reviewedIdentity,
} from '../sandboxActions';
import { accessDenied } from '../../shared';

import type { SandboxTrajectoryState } from './useSandboxTrajectory';

/** What the administrator confirms before a deletion of `sandbox` is requested. */
export function deletionConfirmation(
  sandbox: AdminSandbox,
  memberCount: number,
  { discard, force, resume }: { discard: boolean; force: boolean; resume: boolean },
): string {
  const sessions = `${memberCount} ${memberCount === 1 ? 'session' : 'sessions'}`;
  if (resume && !(discard && givesUpArchive(sandbox)))
    return `Resume the existing deletion request for sandbox ${sandbox.id}, shared by ${sessions}? Its original archive/discard choice and any verified archive receipt will be retained.`;
  const verification = force
    ? `Verify the exact retained container shared by ${sessions} is stopped or dead, and idle. The server refuses if that exact container is still running or has activity; this action does not stop a running container. `
    : '';
  const discarded = discardConfirmation(
    sandbox,
    sessions,
    `Permanently delete sandbox ${sandbox.id}, shared by ${sessions}, without uploading it to S3? Workspace files and native session history on the host will be destroyed and cannot be restored. Live native resume will no longer be available. Chat history and the lifecycle audit remain. Container deletion cannot be undone.`,
  );
  const archived = `Archive to S3 and permanently delete sandbox ${sandbox.id}, shared by ${sessions}? Workspace files and native session history will be uploaded to S3 and verified before the retained container is deleted. Live native resume will no longer be available. Chat history and the lifecycle audit remain. Container deletion cannot be undone.`;
  return verification + (discard ? discarded : archived);
}

/**
 * Why each of the detail page's two delete buttons may not request a deletion
 * of `sandbox` (null when it may), and whether the delete button offers to
 * verify that a sandbox still recorded as running is stopped (`forceDelete`),
 * which sets its label and the confirmation text.
 */
export function deletionControls(
  sandbox: AdminSandbox | undefined,
  serverNow: number,
  deletionPending: boolean,
  deletionComplete: boolean,
): { forceDelete: boolean; deleteBlocked: string | null; discardBlocked: string | null } {
  const idleBlocked = idleBlockedReason(sandbox);
  const forceDelete = Boolean(
    sandbox &&
    sandbox.state === 'running' &&
    !deletionPending &&
    !deletionComplete &&
    sandbox.container_id,
  );
  const deleteBlocked = !sandbox
    ? 'Load the current sandbox before deleting it.'
    : (deletionBusyReason(sandbox) ?? deleteBlockedReason(sandbox, serverNow));
  const discardBlocked = discardBlockedReason(
    sandbox,
    givesUpArchive(sandbox) ? null : deleteBlocked,
    null,
    idleBlocked,
    serverNow,
  );
  return { forceDelete, deleteBlocked, discardBlocked };
}

/**
 * The detail page's deletion request for one render. `requestDeletion` returns
 * at once when the button's reason blocks it or a request is in flight, asks
 * the administrator to confirm, aborts any next-page read, and sends the
 * identity they reviewed. A completed deletion reads the trajectory again. It
 * resolves true once the request went out, false when nothing was sent.
 */
export function deletionRequest(
  {
    moreRequest,
    actionRequest,
    setTrajectory,
    setMoreLoading,
    setDeleting,
    setActionError,
    setDenied,
    setRevision,
  }: Pick<
    SandboxTrajectoryState,
    | 'moreRequest'
    | 'actionRequest'
    | 'setTrajectory'
    | 'setMoreLoading'
    | 'setDeleting'
    | 'setActionError'
    | 'setDenied'
    | 'setRevision'
  >,
  {
    sandbox,
    memberCount,
    forceDelete,
    deleteBlocked,
    discardBlocked,
    deletionRetryExhausted,
  }: {
    sandbox: AdminSandbox | undefined;
    memberCount: number;
    forceDelete: boolean;
    deleteBlocked: string | null;
    discardBlocked: string | null;
    deletionRetryExhausted: boolean;
  },
  confirm: (question: ConfirmQuestion) => Promise<boolean>,
): (discard?: boolean) => Promise<boolean> {
  return async function requestDeletion(discard = false) {
    if (!sandbox || (discard ? discardBlocked : deleteBlocked) || actionRequest.current)
      return false;
    const confirmation = deletionConfirmation(sandbox, memberCount, {
      discard,
      force: forceDelete,
      resume: deletionRetryExhausted,
    });
    const question = sandboxQuestion(discard ? 'discard' : 'delete', 1, confirmation);
    if (!(await confirm(question)) || actionRequest.current) return false;

    const controller = new AbortController();
    actionRequest.current = controller;
    moreRequest.current?.abort();
    moreRequest.current = null;
    setMoreLoading(false);
    setDeleting(true);
    setActionError(null);
    try {
      const reviewed = reviewedIdentity(sandbox);
      const next = await deleteAdminSandbox(
        sandbox.id,
        reviewed,
        controller.signal,
        sandbox.state === 'running',
        discard,
      );
      if (controller.signal.aborted) return true;
      setTrajectory((current) => {
        if (!current) return current;
        return {
          ...current,
          sandbox: next.sandbox,
          observed_at: next.observed_at,
        };
      });
      if (next.sandbox.deletion_state === 'deleted') setRevision((value) => value + 1);
    } catch (cause) {
      if (controller.signal.aborted) return true;
      if (accessDenied(cause)) {
        setTrajectory(null);
        setDenied(true);
      } else {
        setActionError(getErrorMessage(cause));
      }
    } finally {
      if (!controller.signal.aborted) setDeleting(false);
      if (actionRequest.current === controller) actionRequest.current = null;
    }
    return true;
  };
}
