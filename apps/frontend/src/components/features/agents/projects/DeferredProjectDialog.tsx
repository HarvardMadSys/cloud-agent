'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, type Waiting } from '@/lib/onDemand';
import { ComposerDialogLoading } from '../composer/ComposerDialogLoading';

type Props = ComponentProps<typeof import('./ProjectDialog').ProjectDialog>;

function WaitingProjectDialog({
  title,
  onClose,
  waiting,
}: {
  title: 'projects.editTitle' | 'projects.createTitle' | 'projects.deleteAction';
  onClose: () => void;
  waiting: Waiting;
}) {
  const t = useT();
  return (
    <ComposerDialogLoading title={t(title)} onClose={onClose}>
      <PartWaiting {...waiting} />
    </ComposerDialogLoading>
  );
}

/** Lazy-loaded multi-repository Named Project dialog (`Repositories` + `Environment`). */
export const DeferredProjectDialog = onDemand<Props>(
  () => import('./ProjectDialog').then((module) => module.ProjectDialog),
  ({ project, onClose }, waiting) => (
    <WaitingProjectDialog
      title={project ? 'projects.editTitle' : 'projects.createTitle'}
      onClose={onClose}
      waiting={waiting}
    />
  ),
);

type DeleteProps = ComponentProps<typeof import('./DeleteProjectDialog').DeleteProjectDialog>;

export const DeferredDeleteProjectDialog = onDemand<DeleteProps>(
  () => import('./DeleteProjectDialog').then((module) => module.DeleteProjectDialog),
  ({ onClose }, waiting) => (
    <WaitingProjectDialog title="projects.deleteAction" onClose={onClose} waiting={waiting} />
  ),
);

type EnvironmentProps = ComponentProps<
  typeof import('./ProjectEnvironmentBridge').ProjectEnvironmentBridge
>;

/** Only a task targeting a named project needs its built-in environment. */
export const DeferredProjectEnvironment = onDemand<EnvironmentProps>(
  () => import('./ProjectEnvironmentBridge').then((module) => module.ProjectEnvironmentBridge),
  (_, waiting) => (waiting.retry ? <PartWaiting {...waiting} /> : null),
);
