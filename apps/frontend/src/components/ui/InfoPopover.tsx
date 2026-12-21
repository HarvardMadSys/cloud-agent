'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { pageLanguage, popoverContainer, useAnchoredPopover } from './anchoredPopover';
import { useTopLayerEscape } from './useTopLayerEscape';

/**
 * An (i) button that opens longer notes about what is beside it: how a number
 * was made, or what it does not cover. A press opens it, so a mouse, a
 * keyboard and touch all reach the notes, where a `title` needs a mouse.
 *
 * The panel is a dialog that is not modal. It takes focus as it opens, so the
 * arrow keys scroll it and a screen reader reads it. Escape, Tab, a second
 * press of the button and a press outside close it; the first two give focus
 * back to the button. It holds text only: nothing in it takes focus.
 */
export function InfoPopover({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const style = useAnchoredPopover(open, trigger, panel, { maxWidth: 352, maxHeight: 360 });
  // Focus waits for the placement: an element still hidden cannot take it.
  const placed = open && style.visibility === 'visible';

  useEffect(() => {
    if (placed) panel.current?.focus({ preventScroll: true });
  }, [placed]);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event: Event) => {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (panel.current?.contains(target) || trigger.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  useTopLayerEscape(open, () => setOpen(false), trigger);

  const container = open ? popoverContainer(trigger.current) : null;
  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((shown) => !shown)}
        className="ui-focus-ring inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 16 16"
          className="h-3.5 w-3.5 fill-none stroke-current"
          strokeWidth={1.4}
          strokeLinecap="round"
        >
          <circle cx="8" cy="8" r="6.3" />
          <path d="M8 7.4v3.6M8 4.9v.1" />
        </svg>
      </button>
      {container &&
        createPortal(
          <div
            ref={panel}
            id={id}
            role="dialog"
            aria-label={label}
            lang={pageLanguage(trigger.current)}
            tabIndex={-1}
            style={style}
            onKeyDown={(event) => {
              if (event.key !== 'Tab') return;
              event.preventDefault();
              setOpen(false);
              trigger.current?.focus();
            }}
            className="z-[110] overflow-y-auto overscroll-contain rounded-lg border border-border bg-surface-raised p-3 text-xs leading-5 text-foreground shadow-lg outline-none"
          >
            {children}
          </div>,
          container,
        )}
    </>
  );
}
