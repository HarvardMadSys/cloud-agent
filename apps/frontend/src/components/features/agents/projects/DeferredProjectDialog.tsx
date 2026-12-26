'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, type Waiting } from '@/lib/onDemand';
import { ComposerDialogLoading } from '../composer/ComposerDialogLoading';

type Props = ComponentProps<typeof import('./ProjectDialog').ProjectDialog>;

function WaitingProjectDialog({
  isEdit,
  onClose,
  waiting,
}: {
  isEdit: boolean;
  onClose: () => void;
  waiting: Waiting;
}) {
  const t = useT();
  return (
    <ComposerDialogLoading
      title={t(isEdit ? 'projects.editTitle' : 'projects.createTitle')}
      onClose={onClose}
    >
      <PartWaiting {...waiting} />
    </ComposerDialogLoading>
  );
}

/** Lazy-loaded multi-repository Named Project dialog (`Repositories` + `Environment`). */
export const DeferredProjectDialog = onDemand<Props>(
  () => import('./ProjectDialog').then((module) => module.ProjectDialog),
  ({ project, onClose }, waiting) => (
    <WaitingProjectDialog isEdit={Boolean(project)} onClose={onClose} waiting={waiting} />
  ),
);
