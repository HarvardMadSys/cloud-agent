'use client';

import { useCallback, useEffect, useRef } from 'react';
import toast, { type Toast } from 'react-hot-toast';

/** Long enough to read what happened, decide, and get to the button. */
const ACTION_TOAST_MS = 8000;

export interface ActionToastOptions {
  /** One toast per thing acted on: showing the same `id` again replaces it. */
  id: string;
  kind?: 'success' | 'error';
  message: string;
  /** What it was done to, on a line of its own, cut short where it is long. */
  subject?: string;
  /** `run` is told whether the button was used from the keyboard. */
  action: { label: string; run: (keyboard: boolean) => void };
  /**
   * The control the reader used is gone, and they used it from the keyboard:
   * focus goes to the action, unless it is somewhere else by then.
   */
  takeFocus?: boolean;
  /**
   * Gives focus a place when the toast closes under a reader on the keyboard.
   * After a click it is not called: focus would show, and scroll to, a place
   * the reader is not at.
   */
  returnFocus?: () => void;
}

function ActionToastBody({
  message,
  subject,
  label,
  visible,
  takeFocus,
  onAct,
  onHold,
  onClose,
}: {
  message: string;
  subject?: string;
  label: string;
  /** False once it is leaving: focus moving off it then brings nothing back. */
  visible: boolean;
  takeFocus: boolean;
  onAct: (keyboard: boolean) => void;
  onHold: (held: boolean) => void;
  onClose: () => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const focusOnce = useRef(takeFocus);
  useEffect(() => {
    if (!focusOnce.current) return;
    focusOnce.current = false;
    const focused = document.activeElement;
    // The menu button of a row being removed is disabled first, and a browser
    // may still name it as focused.
    if (!focused || focused === document.body || focused.matches(':disabled')) {
      button.current?.focus();
    }
  }, []);
  // Its time runs while the page is seen and the button has no focus.
  const keepTime = useCallback(() => {
    if (visible) onHold(document.hidden || document.activeElement === button.current);
  }, [visible, onHold]);
  useEffect(() => {
    keepTime();
    document.addEventListener('visibilitychange', keepTime);
    return () => document.removeEventListener('visibilitychange', keepTime);
  }, [keepTime]);
  return (
    <span className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <span className="min-w-0">
        {message}
        {subject ? (
          <span className="block max-w-56 truncate font-normal text-secondary">{subject}</span>
        ) : null}
      </span>
      <button
        ref={button}
        type="button"
        // A click made with a key, or by a screen reader, counts no presses.
        onClick={(event) => onAct(event.detail === 0)}
        onFocus={keepTime}
        onBlur={keepTime}
        onKeyDown={(event) => {
          if (event.key !== 'Escape') return;
          event.preventDefault();
          event.stopPropagation();
          onClose();
        }}
        className="ui-focus-ring ui-press ui-link rounded-sm [@media(pointer:coarse)]:-my-3 [@media(pointer:coarse)]:min-h-11"
      >
        {label}
      </button>
    </span>
  );
}

/** A new polite region is often not read out with the words it comes with; a new alert is. */
const ALERT = { role: 'alert', 'aria-live': 'assertive' } as const;

/** How many were shown, which tells one from another that takes its `id` while it is leaving. */
let count = 0;

/**
 * Says what was done, with one button that answers it, such as Undo. It stays
 * for 8 s. The timer stops while the pointer is on the toasts, which the
 * toaster does for every toast, while the button has focus and while the page
 * is hidden; after the last two, the 8 s start again. Escape on the button
 * closes it. The action runs once, and not from a toast that is already leaving.
 */
export function showActionToast(options: ActionToastOptions): void {
  const { id, kind = 'success', message, subject, action } = options;
  const { takeFocus = false, returnFocus } = options;
  const key = (count += 1);
  let closed = false;
  const close = (keyboard: boolean) => {
    closed = true;
    toast.dismiss(id);
    if (keyboard) returnFocus?.();
  };
  const show = (duration: number) => {
    if (!closed) toast[kind](body, { id, duration, ...(kind === 'error' && { ariaProps: ALERT }) });
  };
  const hold = (held: boolean) => show(held ? Infinity : ACTION_TOAST_MS);
  const body = (shown: Toast) => (
    <ActionToastBody
      key={key}
      message={message}
      subject={subject}
      label={action.label}
      visible={shown.visible}
      takeFocus={takeFocus}
      onAct={(keyboard) => {
        if (closed || !shown.visible) return;
        close(keyboard);
        action.run(keyboard);
      }}
      onHold={hold}
      onClose={() => close(true)}
    />
  );
  show(ACTION_TOAST_MS);
}
