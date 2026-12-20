'use client';

import { useCallback, useLayoutEffect, useMemo, useRef, useState, type FocusEvent } from 'react';

/** What a reader opened in a turn's footer (`TurnFooter`). */
export interface FooterOpened {
  /** The tool-call measurements or process details. */
  details: boolean;
  /** The note on a partial measurement. */
  partial: boolean;
}

/** One of the footer's two buttons. */
export type FooterControl = keyof FooterOpened;

/**
 * A turn footer's open details and focus, kept by a parent under which the
 * footer moves. The newest turn's footer is a line of its action row while it
 * runs and a box of its own once it settles, so React mounts it again there;
 * with this, what the reader opened stays open and the focus goes back to the
 * same button.
 */
export interface FooterDisclosure {
  opened: FooterOpened;
  setOpened: (update: (opened: FooterOpened) => FooterOpened) => void;
  /**
   * The button that had the focus, or null once the focus left the footer.
   * React handles no blur while it removes the footer, so after a move this
   * still names the button the reader was on.
   */
  focused: () => FooterControl | null;
  setFocused: (control: FooterControl | null) => void;
}

const CLOSED: FooterOpened = { details: false, partial: false };

/** One disclosure per `key` (the turn and attempt shown): another one starts closed. */
export function useFooterDisclosure(key: string): FooterDisclosure {
  const [state, setState] = useState({ key, opened: CLOSED });
  const focus = useRef<{ key: string; control: FooterControl | null }>({ key, control: null });
  const opened = state.key === key ? state.opened : CLOSED;
  const setOpened = useCallback(
    (update: (opened: FooterOpened) => FooterOpened) =>
      setState((current) => ({
        key,
        opened: update(current.key === key ? current.opened : CLOSED),
      })),
    [key],
  );
  const focused = useCallback(
    () => (focus.current.key === key ? focus.current.control : null),
    [key],
  );
  const setFocused = useCallback(
    (control: FooterControl | null) => {
      focus.current = { key, control };
    },
    [key],
  );
  return useMemo(
    () => ({ opened, setOpened, focused, setFocused }),
    [opened, setOpened, focused, setFocused],
  );
}

/**
 * The footer's side of a `FooterDisclosure`, or its own state when no parent
 * keeps one: what is open, refs for its two buttons, the handlers that follow
 * the focus, and, after a move, the focus put back on the button it was on if
 * it has not gone anywhere else since. The buttons come and go with
 * `hasDetails` and `partial`.
 */
export function useFooterControls(
  disclosure: FooterDisclosure | undefined,
  hasDetails: boolean,
  partial: boolean,
) {
  const [ownOpened, setOwnOpened] = useState(CLOSED);
  const opened = disclosure?.opened ?? ownOpened;
  const setOpened = disclosure?.setOpened ?? setOwnOpened;
  const details = useRef<HTMLButtonElement>(null);
  const partialButton = useRef<HTMLButtonElement>(null);
  const focused = disclosure?.focused;
  const setFocused = disclosure?.setFocused;
  useLayoutEffect(() => {
    const control = focused?.();
    if (!control) return;
    const button = control === 'partial' ? partialButton.current : details.current;
    const lost = document.activeElement === null || document.activeElement === document.body;
    // Without scrolling: the reader stays where they were reading.
    if (button && lost) button.focus({ preventScroll: true });
  }, [focused, hasDetails, partial]);
  const handlers = {
    onFocus: (event: FocusEvent<HTMLElement>) =>
      setFocused?.(event.target === partialButton.current ? 'partial' : 'details'),
    onBlur: (event: FocusEvent<HTMLElement>) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setFocused?.(null);
    },
  };
  return {
    opened,
    toggle: (control: FooterControl) =>
      setOpened((current) => ({ ...current, [control]: !current[control] })),
    details,
    partial: partialButton,
    handlers,
  };
}
