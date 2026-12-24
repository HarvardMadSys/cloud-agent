'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./ChangedFilePreview').ChangedFilePreview>;

function LoadingFile() {
  return <p>{useT()('workspaceFiles.loadingFile')}</p>;
}

/**
 * A changed file as it is now, for a task without a repository. It brings the whole file viewer
 * along, which no other task's Changes need. Waiting looks as the preview does while it reads the
 * file, at the same height, so the files below stay where they are.
 */
export const DeferredChangedFilePreview = onDemand<Props>(
  () => import('./ChangedFilePreview').then((module) => module.ChangedFilePreview),
  (_, waiting) => (
    <div className="flex h-[min(28rem,60vh)] items-center justify-center bg-surface px-6 text-center text-sm text-secondary">
      {waiting.retry ? <PartWaiting {...waiting} /> : <LoadingFile />}
    </div>
  ),
);
