'use client';

import { useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ForkIcon, RewindIcon } from '../conversation/messageIcons';
import { Callout } from '@/components/ui/Callout';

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
      <Callout className="space-y-2">
        <p>{t('fork.dialog.shared')}</p>
        {rewind ? <p>{t('fork.dialog.rewindFiles')}</p> : null}
      </Callout>
    </ConfirmDialog>
  );
}
