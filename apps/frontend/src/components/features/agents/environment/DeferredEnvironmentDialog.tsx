'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { onDemand } from '@/lib/onDemand';
import { ComposerDialogLoading } from '../composer/ComposerDialogLoading';

type Props = ComponentProps<typeof import('./EnvironmentDialog').EnvironmentDialog>;

function Loading({ onClose }: Props) {
  const t = useT();
  return <ComposerDialogLoading title={t('environment.title')} onClose={onClose} />;
}

/** The environment editor, for the pages that only sometimes open it. */
export const DeferredEnvironmentDialog = onDemand<Props>(
  () => import('./EnvironmentDialog').then((module) => module.EnvironmentDialog),
  (props) => <Loading {...props} />,
);
