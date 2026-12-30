'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, type Waiting } from '@/lib/onDemand';
import { DialogLoading } from '@/components/ui/DialogLoading';

type Props = ComponentProps<typeof import('./EnvironmentDialog').EnvironmentDialog>;

function WaitingDialog({ onClose, waiting }: { onClose: () => void; waiting: Waiting }) {
  const t = useT();
  return (
    <DialogLoading title={t('environment.title')} onClose={onClose}>
      <PartWaiting {...waiting} />
    </DialogLoading>
  );
}

/** The environment editor, for the pages that only sometimes open it. */
export const DeferredEnvironmentDialog = onDemand<Props>(
  () => import('./EnvironmentDialog').then((module) => module.EnvironmentDialog),
  ({ onClose }, waiting) => <WaitingDialog onClose={onClose} waiting={waiting} />,
);
