'use client';

import { useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ForkIcon, RewindIcon } from '../conversation/messageIcons';

export type ForkKind = 'fork' | 'rewind';

/**
 * A fork has its own agent session but shares this task's files, so rewinding undoes no file
 * change.
 */
export function ForkConfirmDialog({
  kind,
  onCancel,
  onConfirm,
}: {
  kind: ForkKind;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const t = useT();
  const rewind = kind === 'rewind';
  return (
    <ConfirmDialog
      title={t(rewind ? 'fork.dialog.rewindTitle' : 'fork.dialog.forkTitle')}
      icon={rewind ? <RewindIcon /> : <ForkIcon />}
      cancelLabel={t('fork.dialog.cancel')}
      confirmLabel={t(rewind ? 'fork.dialog.confirmRewind' : 'fork.dialog.confirmFork')}
      initialFocus="confirm"
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      <p>{t(rewind ? 'fork.dialog.rewindBody' : 'fork.dialog.forkBody')}</p>
      <div className="space-y-2 rounded-lg bg-amber-50 px-3 py-2 text-amber-900 ring-1 ring-inset ring-amber-600/15 dark:bg-amber-500/10 dark:text-amber-200 dark:ring-amber-400/20">
        <p>{t('fork.dialog.shared')}</p>
        {rewind ? <p>{t('fork.dialog.rewindFiles')}</p> : null}
      </div>
    </ConfirmDialog>
  );
}
