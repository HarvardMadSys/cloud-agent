'use client';

import { useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import type { PendingFork } from './useJobRunActions';

/**
 * Asks before a Fork or an Edit & rewind, which make a task that shares this
 * one's workspace, and says what sharing it means.
 */
export function ForkConfirmDialog({
  pending,
  onConfirm,
  onCancel,
}: {
  pending: PendingFork | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  const rewind = pending?.draft !== undefined;
  return (
    <ConfirmDialog
      open={pending !== null}
      title={t(rewind ? 'conversationPage.rewindSharedTitle' : 'conversationPage.forkSharedTitle')}
      confirmLabel={t(
        rewind ? 'conversationPage.rewindSharedAction' : 'conversationPage.forkSharedAction',
      )}
      cancelLabel={t('conversationPage.forkSharedCancel')}
      onConfirm={onConfirm}
      onCancel={onCancel}
    >
      <p>{t('conversationPage.forkSharedWorkspace')}</p>
      <p>{t('conversationPage.forkSharedConfirm')}</p>
    </ConfirmDialog>
  );
}
