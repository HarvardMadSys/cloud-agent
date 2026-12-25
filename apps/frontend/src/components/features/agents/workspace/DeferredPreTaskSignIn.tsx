'use client';

import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useLoadWhen, type Waiting } from '@/lib/onDemand';
import { ComposerDialogLoading } from '../composer/ComposerDialogLoading';
import type { PreTaskSignInTarget } from './PreTaskSignInDialog';

interface Props {
  target: PreTaskSignInTarget;
  onClose: () => void;
}

function WaitingDialog({ target, onClose, waiting }: Props & { waiting: Waiting }) {
  const t = useT();
  return (
    <ComposerDialogLoading
      title={t('subscription.signIn', { account: target.account })}
      onClose={onClose}
    >
      <PartWaiting {...waiting} />
    </ComposerDialogLoading>
  );
}

const Dialog = onDemand<Props>(
  () => import('./PreTaskSignInDialog').then((module) => module.PreTaskSignInDialog),
  (props, waiting) => <WaitingDialog {...props} waiting={waiting} />,
);

/**
 * The sign-in before a task, for the new-task page: its code is downloaded once the page offers a
 * plan that can be signed in to now, so that it opens at once.
 */
export function DeferredPreTaskSignIn({
  offered,
  target,
  onClose,
}: {
  offered: boolean;
  target: PreTaskSignInTarget | null;
  onClose: () => void;
}) {
  useLoadWhen(offered, Dialog);
  return target ? <Dialog target={target} onClose={onClose} /> : null;
}
