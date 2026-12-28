'use client';

import type { ReactNode } from 'react';
import { DialogFrame } from './DialogFrame';
import { ErrorText } from './ErrorText';

export interface ConfirmDialogProps {
  title: ReactNode;
  icon?: ReactNode;
  /** The question, with what follows from a yes. */
  children: ReactNode;
  /** The verb. Left out, there is nothing to say yes to, and the dialog only explains. */
  confirmLabel?: string;
  cancelLabel: string;
  /** Whether a yes takes something away: the button is red. */
  danger?: boolean;
  /**
   * The button focused first. Cancel, so that Enter never destroys anything; `confirm` only for a
   * step that takes nothing away.
   */
  initialFocus?: 'cancel' | 'confirm';
  /** What a yes would do is still being read, so it cannot be given yet. */
  waiting?: boolean;
  /** A yes is on its way. The buttons keep focus, and neither does anything. */
  busy?: boolean;
  /** Why the last yes failed. */
  error?: ReactNode;
  lang?: string;
  onCancel: () => void;
  onConfirm: () => void;
}

/**
 * One question, answered yes or no. Escape and a press outside mean no. Its footer has both
 * answers, so there is no close button beside the title.
 */
export function ConfirmDialog({
  title,
  icon,
  children,
  confirmLabel,
  cancelLabel,
  danger = false,
  initialFocus = 'cancel',
  waiting = false,
  busy = false,
  error,
  lang,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  return (
    <DialogFrame
      size="md"
      title={title}
      icon={icon}
      iconTone={danger ? 'danger' : 'neutral'}
      closeLabel={cancelLabel}
      closeButton={false}
      onClose={onCancel}
      busy={busy}
      initialFocus={`button[data-${initialFocus}]`}
      lang={lang}
      bodyDescribes
      footer={
        <>
          <button
            type="button"
            data-cancel=""
            aria-disabled={busy}
            onClick={() => {
              if (!busy) onCancel();
            }}
            className="ui-button ui-button-secondary ui-button-held"
          >
            {cancelLabel}
          </button>
          {confirmLabel ? (
            <button
              type="button"
              data-confirm=""
              aria-disabled={busy || waiting}
              aria-busy={busy}
              onClick={() => {
                if (!busy && !waiting) onConfirm();
              }}
              className={`ui-button ui-button-held ${danger ? 'ui-button-danger' : 'ui-button-primary'}`}
            >
              {confirmLabel}
            </button>
          ) : null}
        </>
      }
    >
      <div className="space-y-3 text-sm leading-6 text-secondary">{children}</div>
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
