'use client';

import type { ReactNode } from 'react';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useRestores } from '../restore/FileRestoresProvider';
import { ForkBlockedProvider, ForkPhaseProvider, type ForkPhase } from './ForkActionButton';
import { ForkConfirmDialog } from './ForkConfirmDialog';
import { copiedFiles, type CopiedFiles, type ForkKind } from './forkKinds';
import { ForkParentProvider } from './ForkParent';
import type { ForkLineage } from './useForkLineage';

interface ForkDialog {
  kind: ForkKind;
  anchorJobId: string;
  /** With the files that the owner was told the copy gets. */
  confirm: (files: CopiedFiles) => void;
  cancel: () => void;
}

function ConfirmFork({ kind, anchorJobId, confirm, cancel }: ForkDialog) {
  const files = copiedFiles(useRestores()?.rows ?? [], anchorJobId);
  return (
    <ForkConfirmDialog
      kind={kind}
      files={files}
      onCancel={cancel}
      onConfirm={() => confirm(files)}
    />
  );
}

export function ForkProviders({
  lineage,
  phase,
  blocked,
  dialog,
  children,
}: {
  lineage: ForkLineage | null;
  phase: ForkPhase;
  blocked: TranslationKey | null;
  dialog: ForkDialog | null;
  children: ReactNode;
}) {
  return (
    <ForkParentProvider value={lineage ? lineage.parent : null}>
      <ForkPhaseProvider value={phase}>
        <ForkBlockedProvider value={blocked}>
          {children}
          {dialog ? <ConfirmFork {...dialog} /> : null}
        </ForkBlockedProvider>
      </ForkPhaseProvider>
    </ForkParentProvider>
  );
}
