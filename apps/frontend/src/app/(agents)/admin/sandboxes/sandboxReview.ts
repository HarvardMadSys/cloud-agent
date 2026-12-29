// What the administrator is asked about before sandboxes are changed: each one as it was read for
// the question, and what follows from a yes. The list behind the question may be read again
// meanwhile, or lose the row: neither changes what was reviewed, which is what is sent.

import type { AdminSandboxDetail } from '@/lib/api/adminSandboxes';

import { countOf } from '../shared';
import {
  givesUpArchive,
  isRecoverable,
  reviewBlockedReason,
  sandboxActionBlocked,
  sandboxActionState,
  withoutContainer,
  type SandboxAction,
} from './sandboxActions';
import { actionConfirmation } from './sandboxConfirmations';

/** A sandbox that something is to be done with, as the page that asks shows it. */
export interface SandboxTarget {
  id: string;
  /** The task's title, where admin pages may show it; the ID names it otherwise. */
  title: string | null;
}

export interface ReviewedSandbox extends SandboxTarget {
  /** Null when it could not be read, and `error` says why. */
  detail: AdminSandboxDetail | null;
  /** When it was read, by the page's clock. */
  observedAtMs: number;
  error: string | null;
}

export interface SandboxResult extends SandboxTarget {
  /** `requested` waits for the server; `completed` is done. */
  status: 'queued' | 'requested' | 'completed' | 'failed' | 'skipped';
  message: string;
}

/** Whether what was asked for has been accepted. */
export const wasAccepted = ({ status }: SandboxResult) =>
  status === 'requested' || status === 'completed';

/**
 * How a sandbox stood when it was read. What the question says and what is sent both go by this,
 * so that no sandbox joins those that were asked about while the question is open.
 */
export const stateWhenRead = ({ detail, observedAtMs }: ReviewedSandbox) =>
  sandboxActionState(detail, observedAtMs, observedAtMs);

/** Why `kind` cannot be applied to a sandbox as it was read, or null when it can. */
export function blockedReason(
  item: ReviewedSandbox,
  kind: SandboxAction,
  nowMs: number,
): string | null {
  if (!item.detail) return item.error ?? 'The sandbox has not been read yet.';
  const { sandbox } = item.detail;
  const aged = reviewBlockedReason(sandbox, item.observedAtMs, nowMs);
  if (aged) return aged;
  if (kind === 'archive' && sandbox.archived_at) return 'It is not on the list any more.';
  if (kind === 'restore' && !sandbox.archived_at) return 'It is already on the list.';
  const state = stateWhenRead(item);
  const blocked = sandboxActionBlocked(kind, state);
  if (blocked) return blocked;
  if (kind === 'recover' && !isRecoverable(sandbox))
    return 'Only a lost sandbox that still has a checkpoint can be restored here.';
  if (kind === 'discard' && state.deletionRetryExhausted && !givesUpArchive(sandbox))
    return 'Its deletion has already been requested. Use Resume deletion.';
  return null;
}

const NEW_ENTRY = 'It returns when its server reports it running or new work resumes.';

function discardedMany(items: ReviewedSandbox[]): string {
  const sandboxes = items.flatMap((item) => (item.detail ? [item.detail.sandbox] : []));
  const absent = sandboxes.filter(withoutContainer);
  const restorable = absent.filter((sandbox) => sandbox.restorable).length;
  const cold = sandboxes.filter(
    (sandbox) => sandbox.state === 'cold' && !withoutContainer(sandbox),
  ).length;
  const parts = [
    'Workspace files and agent session history on the server are destroyed without an S3 archive and cannot be restored. The agent’s sessions cannot be resumed. Chat history remains.',
  ];
  if (cold)
    parts.push(
      `${cold} of them exist only as a checkpoint in S3: they are deleted at once. The files saved in it are lost to their tasks, the tasks cannot continue, and their queued messages fail. The checkpoints stay in S3 under the bucket’s lifecycle rules.`,
    );
  if (absent.length)
    parts.push(`${absent.length} of them have no container, and their tasks cannot continue.`);
  if (restorable)
    parts.push(
      `The files saved in the checkpoint of ${restorable} of these are lost to their tasks.`,
    );
  return parts.join(' ');
}

/** What follows for several sandboxes at once. */
function consequenceForMany(kind: SandboxAction, items: ReviewedSandbox[]): string {
  if (kind === 'stop')
    return 'Workspace files are kept. New work is blocked until the server confirms the stop.';
  if (kind === 'archive')
    return `Containers, workspace files, agent sessions and chat history are kept. ${NEW_ENTRY}`;
  if (kind !== 'delete' && kind !== 'discard') return '';
  const running = items.some((item) => item.detail?.sandbox.state === 'running');
  const verified = running
    ? 'Where one is recorded as running, the server first verifies that its container is stopped or dead, and idle; it does not stop a running one. '
    : '';
  const lost =
    kind === 'discard'
      ? discardedMany(items)
      : 'Workspace files and agent session history are uploaded to S3 and verified first. The agent’s sessions cannot be resumed. Chat history remains.';
  return verified + lost;
}

/** What a yes does to the sandboxes that can be changed, `skipped` others being left alone. */
export function reviewText(
  kind: SandboxAction,
  eligible: ReviewedSandbox[],
  skipped: number,
): string {
  const [first] = eligible;
  if (eligible.length === 1 && !skipped && first.detail) {
    const { sandbox } = first.detail;
    return (
      actionConfirmation(kind, sandbox, stateWhenRead(first)) ?? 'Nothing else about it changes.'
    );
  }
  const tasks = eligible.reduce((sum, item) => sum + (item.detail?.sandbox.member_count ?? 0), 0);
  const scope = `${countOf(eligible.length, 'sandbox', 'sandboxes')} with ${countOf(tasks, 'task', 'tasks')}. `;
  const left = skipped
    ? `${skipped} other selected ${skipped === 1 ? 'sandbox is' : 'sandboxes are'} left alone, for the reason under ${skipped === 1 ? 'it' : 'each'}. `
    : '';
  return (scope + left + consequenceForMany(kind, eligible)).trimEnd();
}

/** What the server's answer to an accepted change means for its sandbox. */
export function appliedResult(
  kind: SandboxAction,
  next: AdminSandboxDetail | undefined,
): Pick<SandboxResult, 'status' | 'message'> {
  if (kind === 'stop')
    return { status: 'requested', message: 'Stop requested. Waiting for the server.' };
  if (kind === 'archive') return { status: 'completed', message: 'Removed from the list.' };
  if (kind === 'restore') return { status: 'completed', message: 'Put back on the list.' };
  if (kind === 'recover')
    return { status: 'completed', message: 'The next message restores it from its checkpoint.' };
  // Only a sandbox that no server holds is deleted by the request itself.
  if (next?.sandbox?.deletion_state !== 'deleted')
    return { status: 'requested', message: 'Deletion requested. Waiting for the server.' };
  return {
    status: 'completed',
    message: next.sandbox.container_id
      ? 'Deleted at once: only its checkpoint in S3 held it, so no server was asked.'
      : 'Deleted at once: it had no container, and its server is gone.',
  };
}
