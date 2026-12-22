'use client';

import { useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { DialogCloseButton } from '@/components/ui/DialogCloseButton';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { ExitGhost } from '@/lib/exitGhost';

export const FIELD = 'ui-input mt-1 w-full';
export const BUTTON = 'ui-button ui-button-secondary';
export const PRIMARY = 'ui-button ui-button-primary';
// For a button aria-disabled while what it started runs: a disabled one would lose focus.
export const WAITING = 'ui-button-held';

export function SshDialogFrame({
  title,
  closeLabel,
  busy,
  onClose,
  initialFocus,
  children,
}: {
  title: string;
  closeLabel: string;
  busy: boolean;
  onClose: () => void;
  initialFocus?: string;
  children: React.ReactNode;
}) {
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  useModalDialog(panel, { busy, onClose, initialFocus });
  if (typeof document === 'undefined') return null;
  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={closeLabel}
        disabled={busy}
        onClick={onClose}
        className="ui-scrim absolute inset-0 cursor-default"
      />
      <div
        ref={panel}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-busy={busy}
        className="ui-dialog-panel relative max-h-full w-full max-w-lg overflow-y-auto rounded-2xl border border-gray-200 bg-white p-6 shadow-card dark:border-white/10 dark:bg-gray-900"
      >
        <div className="flex items-start justify-between gap-4">
          <h2 id={`${id}-title`} className="text-lg font-semibold text-gray-900 dark:text-gray-100">
            {title}
          </h2>
          <DialogCloseButton label={closeLabel} disabled={busy} onClick={onClose} />
        </div>
        {children}
      </div>
      <ExitGhost />
    </div>,
    document.body,
  );
}
