'use client';

import { createContext, useContext, type ComponentProps, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { PartWaiting } from '@/components/ui/PartWaiting';
import type { AgentJobApi } from '@/lib/api/agents';
import '@/lib/i18n/dictionaries/restore';
import { onDemand, useLoadWhen, type Waiting } from '@/lib/onDemand';
import type { AgentJob } from '../types';
import { useFileRestores, type FileRestores } from './useFileRestores';

function DialogWaiting({ onClose, ...waiting }: Waiting & { onClose: () => void }) {
  const t = useT();
  return (
    <ConfirmDialog
      title={t('restore.action')}
      cancelLabel={t('restore.cancel')}
      onCancel={onClose}
      onConfirm={onClose}
    >
      <PartWaiting {...waiting} />
    </ConfirmDialog>
  );
}

type DialogProps = ComponentProps<typeof import('./RestoreFilesDialog').RestoreFilesDialog>;

const RestoreFilesDialog = onDemand<DialogProps>(
  () => import('./RestoreFilesDialog').then((module) => module.RestoreFilesDialog),
  ({ onClose }, waiting) => <DialogWaiting {...waiting} onClose={onClose} />,
);

const FileRestoresContext = createContext<FileRestores | null>(null);

/** The page's restores, or null outside a conversation. */
export const useRestores = () => useContext(FileRestoresContext);

/** Goes up when a restore may have changed files; their number may stay as it was. */
export const useRestoredVersion = () => useRestores()?.version ?? 0;

export function FileRestoresProvider({
  job,
  threadJobs,
  children,
}: {
  job: AgentJob;
  threadJobs: readonly AgentJobApi[];
  children: ReactNode;
}) {
  const restores = useFileRestores(job, threadJobs);
  const { asked, ask, settled, done, blocked } = restores;
  useLoadWhen(restores.runs.size > 0, RestoreFilesDialog);
  return (
    <FileRestoresContext.Provider value={restores}>
      {children}
      {asked ? (
        <RestoreFilesDialog
          key={asked.id}
          request={asked}
          blocked={blocked}
          onClose={() => ask(null)}
          onSettled={settled}
          onDone={done}
        />
      ) : null}
    </FileRestoresContext.Provider>
  );
}
