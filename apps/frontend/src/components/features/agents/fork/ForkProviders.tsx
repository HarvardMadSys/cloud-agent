'use client';

import type { ReactNode } from 'react';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ForkBlockedProvider, ForkPhaseProvider, type ForkPhase } from './ForkActionButton';
import { ForkConfirmDialog, type ForkKind } from './ForkConfirmDialog';
import { ForkParentProvider } from './ForkParent';
import type { ForkLineage } from './useForkLineage';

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
  dialog: { kind: ForkKind; confirm: () => void; cancel: () => void } | null;
  children: ReactNode;
}) {
  return (
    <ForkParentProvider value={lineage ? lineage.parent : null}>
      <ForkPhaseProvider value={phase}>
        <ForkBlockedProvider value={blocked}>
          {children}
          {dialog ? (
            <ForkConfirmDialog
              kind={dialog.kind}
              onCancel={dialog.cancel}
              onConfirm={dialog.confirm}
            />
          ) : null}
        </ForkBlockedProvider>
      </ForkPhaseProvider>
    </ForkParentProvider>
  );
}
