'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { LoadingLine } from '@/components/ui/LoadingLine';

/** Own focus and Escape while an optional dialog's code is downloading. */
export function ComposerDialogLoading({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  /** In place of the plain Loading line. */
  children?: ReactNode;
}) {
  const t = useT();
  return (
    <DialogFrame standIn title={title} closeLabel={t('skills.cancel')} onClose={onClose}>
      {children ?? <LoadingLine className="text-sm">{t('common.loading')}</LoadingLine>}
    </DialogFrame>
  );
}
