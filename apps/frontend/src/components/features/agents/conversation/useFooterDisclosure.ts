'use client';

import { useCallback, useLayoutEffect, useMemo, useRef, useState, type FocusEvent } from 'react';

interface FooterOpened {
  /** The tool-call measurements or process details. */
  details: boolean;
  /** The note on a partial measurement. */
  partial: boolean;
}

type FooterControl = keyof FooterOpened;

/**
 * A turn footer's open details and focus, kept by a parent: the newest turn's footer is mounted
 * again elsewhere once it settles, and what the reader opened stays open.
 */
export interface FooterDisclosure {
  opened: FooterOpened;
  setOpened: (update: (opened: FooterOpened) => FooterOpened) => void;
  /**
   * The button that had the focus, or null once the focus left the footer. React handles no blur
   * while it removes the footer, so after a move this still names the button the reader was on.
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
 * The footer's side of a `FooterDisclosure`. After a move, the focus goes back to the button it
 * was on if it has not gone anywhere else since.
 */
export function useFooterControls(
  { opened, setOpened, focused, setFocused }: FooterDisclosure,
  hasDetails: boolean,
  partial: boolean,
) {
  const details = useRef<HTMLButtonElement>(null);
  const partialButton = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const control = focused();
    if (!control) return;
    const button = control === 'partial' ? partialButton.current : details.current;
    const lost = document.activeElement === null || document.activeElement === document.body;
    if (lost) button?.focus({ preventScroll: true });
  }, [focused, hasDetails, partial]);
  const handlers = {
    onFocus: ({ target }: FocusEvent<HTMLElement>) => {
      // Retry goes with the failure it answers, and leaves no button to give the focus back to.
      if (target.closest('[role="status"]')) setFocused(null);
      else setFocused(target === partialButton.current ? 'partial' : 'details');
    },
    onBlur: (event: FocusEvent<HTMLElement>) => {
      if (!event.currentTarget.contains(event.relatedTarget)) setFocused(null);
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
