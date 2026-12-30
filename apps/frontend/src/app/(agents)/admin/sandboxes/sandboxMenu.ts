import type { RowMenuItem } from '@/components/ui/RowMenu';
import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import type { SandboxAsk } from './SandboxActionDialog';
import {
  givesUpArchive,
  idleBlockedReason,
  isDeletionPending,
  isRecoverable,
} from './sandboxActions';

type Ask = (ask: SandboxAsk) => void;

/** Whether Stop is offered. The question about it still reads the terminals from the server. */
export const canStop = (sandbox: AdminSandbox): boolean =>
  sandbox.state === 'running' &&
  idleBlockedReason(sandbox) === null &&
  !isDeletionPending(sandbox) &&
  sandbox.deletion_state !== 'deleted';

/**
 * What can be done with one sandbox. An action that it does not allow just now stays in the menu
 * where the reason is worth knowing: the dialog it opens reads the sandbox again and says it.
 */
export function sandboxMenu(
  sandbox: AdminSandbox,
  onAsk: Ask,
  { withStop = true }: { withStop?: boolean } = {},
): RowMenuItem[] {
  const targets = [{ id: sandbox.id, title: sandbox.title ?? null }];
  const item = (
    label: string,
    kind: SandboxAsk['kind'],
    more: Partial<RowMenuItem> = {},
  ): RowMenuItem => ({ label, onSelect: () => onAsk({ kind, targets }), ...more });
  const items: RowMenuItem[] = [];
  if (withStop && canStop(sandbox)) items.push(item('Stop', 'stop'));
  if (isRecoverable(sandbox)) items.push(item('Restore a checkpoint', 'recover'));
  if (sandbox.archived_at) items.push(item('Put back on the list', 'restore'));
  else items.push(item('Remove from the list', 'archive'));
  if (sandbox.deletion_state === 'deleted') return items;
  const stopped = Boolean(sandbox.deletion_retry_exhausted_at);
  const red = { destructive: true, separated: true };
  const resume = () => onAsk({ kind: 'delete', targets, resume: true });
  if (stopped) items.push(item('Resume deletion', 'delete', { ...red, onSelect: resume }));
  else items.push(item('Archive and delete', 'delete', red));
  if (!stopped || givesUpArchive(sandbox))
    items.push(item('Delete without archive', 'discard', { destructive: true }));
  return items;
}
