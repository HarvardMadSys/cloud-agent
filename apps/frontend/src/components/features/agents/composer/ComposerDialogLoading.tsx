'use client';

import { useId, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { LoadingDialogExit } from '@/components/ui/dialogMotion';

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
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useModalDialog(panel, { onClose, initialFocus: 'button', returnFocus });
  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="ui-scrim fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="ui-dialog-panel w-full max-w-xl rounded-2xl border border-gray-200 bg-white p-6 shadow-card dark:border-white/10 dark:bg-gray-900"
      >
        <div className="flex items-center justify-between gap-4">
          <h2 id={titleId} className="text-lg font-semibold text-gray-900 dark:text-gray-100">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="ui-focus-ring ui-press rounded-md px-2 py-1"
          >
            {t('skills.cancel')}
          </button>
        </div>
        {children ?? (
          <p role="status" className="mt-4 text-sm text-gray-500 dark:text-gray-400">
            {t('common.loading')}
          </p>
        )}
      </div>
      <LoadingDialogExit />
    </div>,
    document.body,
  );
}
