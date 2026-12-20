'use client';

import { useLayoutEffect, useState, type CSSProperties, type RefObject } from 'react';

/**
 * The least height a panel is usable in: a search box, a row or two and a
 * footer. A panel that asks for less needs only what it asks for.
 */
const USABLE_HEIGHT = 200;

/** Where a panel can go, in the coordinates `getBoundingClientRect` uses. */
export interface ComposerMenuRoom {
  /** Top and bottom of the visible area the panel must stay inside. */
  top: number;
  bottom: number;
  /** Top and bottom of the box the panel is anchored to. */
  anchorTop: number;
  anchorBottom: number;
  /** The height the panel would take unconstrained. */
  wanted: number;
}

/** What the panel does with focus while it is open. */
export interface ComposerMenuOptions {
  /**
   * The panel takes focus from the box (the repository and plus menus), so it
   * may cover the composer. A list the owner types through, such as the
   * commands, leaves the caret in the box and must not draw over it.
   */
  takesFocus?: boolean;
}

export function composerMenuStyle(
  room: ComposerMenuRoom,
  { takesFocus = false }: ComposerMenuOptions = {},
): CSSProperties {
  const above = room.anchorTop - room.top - 8;
  const below = room.bottom - room.anchorBottom - 8;
  // Below when there is more room there and the panel would not fit
  // above. A composer near the top of the page left a tall panel, such as
  // the repository list, three rows of space above it.
  const placeBelow = (above < 120 || room.wanted > above) && below > above;
  const side = placeBelow ? below : above;
  if (takesFocus && side < Math.min(room.wanted, USABLE_HEIGHT)) {
    // Neither side has room: a short window with the composer high on the
    // page, where New task puts it. The panel covers the composer from the top
    // of the visible area down, rather than cutting off its footer. A list
    // typed through stays beside the box, shorter, and scrolls.
    return {
      maxHeight: Math.max(0, Math.floor(room.bottom - room.top)),
      top: `${Math.round(room.top - room.anchorTop)}px`,
      bottom: 'auto',
    };
  }
  return {
    maxHeight: Math.max(0, Math.floor(side)),
    ...(placeBelow ? { top: 'calc(100% + 8px)', bottom: 'auto' } : {}),
  };
}

/** Keep the anchored panel inside the visible conversation, including on resize. */
export function useComposerMenuLayout(
  open: boolean,
  panel: RefObject<HTMLDivElement>,
  { takesFocus = false }: ComposerMenuOptions = {},
) {
  const [style, setStyle] = useState<CSSProperties>();
  useLayoutEffect(() => {
    if (!open) return;
    const anchor = panel.current?.offsetParent;
    if (!(anchor instanceof HTMLElement)) return;
    function update() {
      const viewport = window.visualViewport;
      let top = (viewport?.offsetTop ?? 0) + 8;
      let bottom = (viewport?.offsetTop ?? 0) + (viewport?.height ?? window.innerHeight) - 8;
      for (let parent = anchor!.parentElement; parent; parent = parent.parentElement) {
        if (
          parent.tagName === 'MAIN' ||
          /(auto|scroll|hidden|clip)/.test(getComputedStyle(parent).overflowY)
        ) {
          const bounds = parent.getBoundingClientRect();
          top = Math.max(top, bounds.top + 8);
          bottom = Math.min(bottom, bounds.bottom - 8);
        }
      }
      const bounds = anchor!.getBoundingClientRect();
      setStyle(
        composerMenuStyle(
          {
            top,
            bottom,
            // A panel's `top` is measured from inside the anchor's border.
            anchorTop: bounds.top + anchor!.clientTop,
            anchorBottom: bounds.bottom,
            wanted: wantedHeight(panel.current),
          },
          { takesFocus },
        ),
      );
    }
    update();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(anchor);
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, true);
    window.visualViewport?.addEventListener('resize', update);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', update);
      window.removeEventListener('scroll', update, true);
      window.visualViewport?.removeEventListener('resize', update);
    };
  }, [open, panel, takesFocus]);
  return style;
}

/**
 * The height a panel would take unconstrained. What a scrolling child hides is
 * counted too: that list is the part a short space squeezes.
 */
function wantedHeight(panel: HTMLElement | null): number {
  if (!panel) return 0;
  let height = panel.scrollHeight;
  for (const child of Array.from(panel.children)) {
    height += Math.max(0, child.scrollHeight - child.clientHeight);
  }
  return height;
}
