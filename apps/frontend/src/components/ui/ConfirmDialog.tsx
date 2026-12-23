'use client';

import type { ReactNode, RefObject } from 'react';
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
  /** A yes is on its way: nothing can be pressed until it is answered. */
  busy?: boolean;
  /** Why the last yes failed. */
  error?: ReactNode;
  lang?: string;
  returnFocus?: RefObject<HTMLElement>;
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
  busy = false,
  error,
  lang,
  returnFocus,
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
      returnFocus={returnFocus}
      lang={lang}
      bodyDescribes
      footer={
        <>
          <button
            type="button"
            data-cancel=""
            disabled={busy}
            onClick={onCancel}
            className="ui-button ui-button-secondary"
          >
            {cancelLabel}
          </button>
          {confirmLabel ? (
            <button
              type="button"
              data-confirm=""
              disabled={busy}
              onClick={onConfirm}
              className={`ui-button ${danger ? 'ui-button-danger' : 'ui-button-primary'}`}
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
