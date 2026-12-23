'use client';

import { useEffect, useId, useRef, type ReactNode } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';

// Compact with a mouse, a full target under a finger.
const BUTTON = 'ui-button-held min-h-8 [@media(pointer:coarse)]:min-h-11';

/**
 * One question asked where the control that raised it is, so the page around it stays in view. A
 * step that needs the whole page's attention asks in a `ConfirmDialog` instead.
 *
 * It starts on the way back, and Escape takes it. When it closes with focus still in it, focus
 * goes back to the control that opened it.
 */
export function ConfirmInline({
  title,
  children,
  confirmLabel,
  cancelLabel,
  danger = true,
  busy = false,
  held = false,
  className = '',
  onConfirm,
  onCancel,
}: {
  title: ReactNode;
  /** What follows from a yes, or what it reaches. */
  children?: ReactNode;
  confirmLabel: string;
  cancelLabel: string;
  /** Whether a yes takes something away: the button is red. */
  danger?: boolean;
  /** A yes is on its way. The buttons keep focus, and neither does anything. */
  busy?: boolean;
  /** A yes has to wait, as while what it reaches is being counted. */
  held?: boolean;
  className?: string;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const question = useRef<HTMLDivElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    opener.current ??= document.activeElement;
    const button = cancel.current;
    button?.focus({ preventScroll: true });
    // All of it, and not only the button: under a list's last row it opens below the view.
    question.current?.scrollIntoView?.({ block: 'nearest' });
    return () => {
      // After the page has settled: whoever closed it may have put focus somewhere already.
      queueMicrotask(() => {
        const from = opener.current;
        if (document.activeElement !== document.body) return;
        if (from instanceof HTMLElement && from.isConnected) from.focus({ preventScroll: true });
      });
    };
  }, []);

  return (
    <div
      ref={question}
      role="alertdialog"
      aria-labelledby={`${id}-title`}
      aria-describedby={children ? `${id}-body` : undefined}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || isComposingText(event.nativeEvent)) return;
        event.stopPropagation();
        if (!busy) onCancel();
      }}
      className={className}
    >
      <p id={`${id}-title`} className="text-pretty text-sm leading-5 text-foreground">
        {title}
      </p>
      {children ? (
        <div id={`${id}-body`} className="mt-1 text-pretty text-[13px] leading-5 text-secondary">
          {children}
        </div>
      ) : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={held}
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onConfirm();
          }}
          className={`ui-button ${danger ? 'ui-button-danger' : 'ui-button-primary'} ${BUTTON}`}
        >
          {confirmLabel}
        </button>
        <button
          ref={cancel}
          type="button"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onCancel();
          }}
          className={`ui-button ui-button-secondary ${BUTTON}`}
        >
          {cancelLabel}
        </button>
      </div>
    </div>
  );
}
