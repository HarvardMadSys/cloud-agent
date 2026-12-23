'use client';

import type { ReactNode, RefObject } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';

/** Own focus and Escape while an optional dialog's code is downloading. */
export function ComposerDialogLoading({
  title,
  onClose,
  returnFocus,
  children,
}: {
  title: string;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement>;
  /** In place of the plain Loading line. */
  children?: ReactNode;
}) {
  const t = useT();
  return (
    <DialogFrame
      standIn
      title={title}
      closeLabel={t('skills.cancel')}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      {children ?? (
        <p role="status" className="text-sm text-secondary">
          {t('common.loading')}
        </p>
      )}
    </DialogFrame>
  );
}
