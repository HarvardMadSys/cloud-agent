'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, type Waiting } from '@/lib/onDemand';
import { FORK_TITLES } from './forkKinds';

type DialogProps = ComponentProps<typeof import('./ForkConfirmDialog').ForkConfirmDialog>;

function DialogWaiting({
  kind,
  onCancel,
  ...waiting
}: Waiting & Pick<DialogProps, 'kind' | 'onCancel'>) {
  const t = useT();
  return (
    <ConfirmDialog
      title={t(FORK_TITLES[kind])}
      cancelLabel={t('fork.dialog.cancel')}
      onCancel={onCancel}
      onConfirm={onCancel}
    >
      <PartWaiting {...waiting} />
    </ConfirmDialog>
  );
}

/** Loads once the page is open, so that it opens at once. */
export const ForkConfirmDialog = onDemand<DialogProps>(
  () => import('./ForkConfirmDialog').then((module) => module.ForkConfirmDialog),
  ({ kind, onCancel }, waiting) => <DialogWaiting {...{ kind, onCancel }} {...waiting} />,
);
