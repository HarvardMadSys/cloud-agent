'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { SCROLL_AREA } from './ScrollArea';
import { createPortal } from 'react-dom';
import { pageLanguage, popoverContainer, useAnchoredPopover } from './anchoredPopover';
import { useDismissOutside } from './useDismissOutside';
import { useTopLayerEscape } from './useTopLayerEscape';

/** The link that Tab goes to next in `panel`: none past the last, or with Shift past the first. */
function nextLink(panel: HTMLElement, back: boolean): HTMLElement | undefined {
  const links = Array.from(panel.querySelectorAll<HTMLElement>('a[href], button:not(:disabled)'));
  const at = links.findIndex((link) => link === document.activeElement);
  if (back) return at > 0 ? links[at - 1] : undefined;
  return links[at + 1];
}

/**
 * An (i) button that opens notes in a non-modal dialog, so mouse, keyboard and touch all reach
 * them, and the links in them. `actions` stay in view under the notes; one that ends what the notes
 * are open for calls the `close` it is given.
 */
export function InfoPopover({
  label,
  actions,
  children,
}: {
  label: string;
  actions?: (close: () => void) => ReactNode;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const style = useAnchoredPopover(open, trigger, panel, { maxWidth: 352, maxHeight: 360 });
  // A hidden element cannot take focus, so wait for the placement.
  const placed = open && style.visibility === 'visible';

  useEffect(() => {
    if (placed) panel.current?.focus({ preventScroll: true });
  }, [placed]);

  const close = () => setOpen(false);
  const closeAndReturn = () => {
    setOpen(false);
    trigger.current?.focus();
  };
  useDismissOutside(open, [panel, trigger], close);
  useTopLayerEscape(open, close, trigger);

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
              const next = nextLink(event.currentTarget, event.shiftKey);
              if (!next) setOpen(false);
              (next ?? trigger.current)?.focus();
            }}
            className={`z-[110] rounded-lg border border-border bg-surface-raised p-3 text-xs leading-5 text-foreground shadow-lg outline-none ${SCROLL_AREA}`}
          >
            {children}
            {actions ? (
              <div className="sticky -bottom-3 -mx-3 -mb-3 mt-3 flex items-center gap-0.5 border-t border-border bg-surface-raised p-1">
                {actions(closeAndReturn)}
              </div>
            ) : null}
          </div>,
          container,
        )}
    </>
  );
}
