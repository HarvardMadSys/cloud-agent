'use client';

// A question the app asks before an action, in the app's own modal card rather
// than the browser's `confirm()`: it follows the theme and the language, and
// can explain what it asks about.

import { useId, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useModalDialog } from './useModalDialog';

export type ConfirmDialogProps = {
  title: string;
  /** What the action does, in a sentence or two. */
  children: ReactNode;
  confirmLabel: string;
  cancelLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
};

function ConfirmPanel({
  title,
  children,
  confirmLabel,
  cancelLabel,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useModalDialog(panel, { onClose: onCancel, initialFocus: 'button[data-confirm]' });
  return createPortal(
    <div className="fixed inset-0 z-[80] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={cancelLabel}
        onClick={onCancel}
        className="absolute inset-0 cursor-default bg-gray-900/25 dark:bg-black/50"
      />
      <div
        ref={panel}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={`${id}-body`}
        className="ui-card relative max-h-full w-full max-w-md overflow-y-auto p-6 shadow-xl"
      >
        <h2 id={`${id}-title`} className="text-base font-semibold text-foreground">
          {title}
        </h2>
        <div id={`${id}-body`} className="mt-2 space-y-2 text-sm leading-relaxed text-muted">
          {children}
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" onClick={onCancel} className="ui-button ui-button-ghost">
            {cancelLabel}
          </button>
          <button
            type="button"
            data-confirm
            onClick={onConfirm}
            className="ui-button ui-button-primary"
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/**
 * Asks before an action. Escape, the backdrop and Cancel call `onCancel`;
 * focus starts on the confirming button and returns to where it was.
 */
export function ConfirmDialog({ open, ...props }: ConfirmDialogProps & { open: boolean }) {
  return open ? <ConfirmPanel {...props} /> : null;
}
