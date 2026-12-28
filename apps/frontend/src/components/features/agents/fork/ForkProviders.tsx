'use client';

import type { ComponentProps, ReactNode } from 'react';

import { PartWaiting } from '@/components/ui/PartWaiting';
import type { TranslationKey } from '@/lib/i18n/translate';
import { onDemand, useLoadWhen } from '@/lib/onDemand';
import { useRestores } from '../restore/FileRestoresProvider';
import { ForkBlockedProvider, ForkPhaseProvider, type ForkPhase } from './ForkActionButton';
import { ForkConfirmDialog, type ForkKind } from './ForkConfirmDialog';
import { ForkParentProvider } from './ForkParent';
import type { ForkLineage } from './useForkLineage';

type RewindProps = ComponentProps<typeof import('../restore/RewindDialog').RewindDialog>;

const RewindDialog = onDemand<RewindProps>(
  () => import('../restore/RewindDialog').then((module) => module.RewindDialog),
  ({ onCancel, onConfirm }, waiting) => (
    <ForkConfirmDialog
      kind="rewind"
      files={<PartWaiting {...waiting} />}
      {...{ onCancel, onConfirm }}
    />
  ),
);

interface ForkDialog {
  kind: ForkKind;
  anchorJobId: string;
  confirm: () => void;
  cancel: () => void;
}

function ConfirmFork({ kind, anchorJobId, confirm, cancel }: ForkDialog) {
  const restores = useRestores();
  const answers = { onCancel: cancel, onConfirm: confirm };
  // The files go back to where the fork's conversation ends, which may be before several runs.
  const run = restores?.rows.find((_, index, rows) => rows[index - 1]?.id === anchorJobId);
  if (kind !== 'rewind' || !run || !restores?.runs.has(run.id))
    return <ForkConfirmDialog kind={kind} {...answers} />;
  return (
    <RewindDialog run={run} blocked={restores.blocked} onSettled={restores.settled} {...answers} />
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
  useLoadWhen((useRestores()?.runs.size ?? 0) > 0, RewindDialog);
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
