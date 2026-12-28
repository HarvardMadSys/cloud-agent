'use client';

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';
import { ConfirmDialog, type ConfirmDialogProps } from '@/components/ui/ConfirmDialog';
import { ForkIcon, RewindIcon } from '../conversation/messageIcons';
import { Callout } from '@/components/ui/Callout';

export type ForkKind = 'fork' | 'rewind';

/**
 * A fork has its own agent session but shares this task's files, so rewinding undoes no file
 * change, unless `files` offers to.
 */
export function ForkConfirmDialog({
  kind,
  files,
  confirmLabel,
  ...dialog
}: {
  kind: ForkKind;
  /** The choice to restore the files too, where there is one. */
  files?: ReactNode;
  confirmLabel?: string;
} & Pick<ConfirmDialogProps, 'waiting' | 'busy' | 'error' | 'onCancel' | 'onConfirm'>) {
  const t = useT();
  const rewind = kind === 'rewind';
  return (
    <ConfirmDialog
      title={t(rewind ? 'fork.dialog.rewindTitle' : 'fork.dialog.forkTitle')}
      icon={rewind ? <RewindIcon /> : <ForkIcon />}
      cancelLabel={t('fork.dialog.cancel')}
      confirmLabel={
        confirmLabel ?? t(rewind ? 'fork.dialog.confirmRewind' : 'fork.dialog.confirmFork')
      }
      initialFocus="confirm"
      {...dialog}
    >
      <p>{t(rewind ? 'fork.dialog.rewindBody' : 'fork.dialog.forkBody')}</p>
      <Callout className="space-y-2">
        <p>{t('fork.dialog.shared')}</p>
        {rewind && !files ? <p>{t('fork.dialog.rewindFiles')}</p> : null}
      </Callout>
      {files}
    </ConfirmDialog>
  );
}
