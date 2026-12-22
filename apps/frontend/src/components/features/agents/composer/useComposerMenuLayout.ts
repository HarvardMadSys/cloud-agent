'use client';

import { useLayoutEffect, useState, type CSSProperties, type RefObject } from 'react';
import { USABLE_HEIGHT } from './composerFrame';

/** Where a panel can go, in the coordinates `getBoundingClientRect` uses. */
interface ComposerMenuRoom {
  /** Top and bottom of the visible area the panel must stay inside. */
  top: number;
  bottom: number;
  /** Top and bottom of the box the panel is anchored to. */
  anchorTop: number;
  anchorBottom: number;
  /** The height the panel would take unconstrained. */
  wanted: number;
}

/**
 * Where the command list goes: under the box when it has `USABLE_HEIGHT` of
 * room there, or all of a shorter list's height, as the composer's popovers do
 * (`useComposerPlacement`); else on the side with more room. The owner types
 * through the list with the caret in the box, so it stays beside the box,
 * shorter, and scrolls, and never draws over the line being typed.
 */
export function composerMenuStyle(room: ComposerMenuRoom): CSSProperties {
  const above = room.anchorTop - room.top - 8;
  const below = room.bottom - room.anchorBottom - 8;
  const placeBelow = below >= Math.min(room.wanted, USABLE_HEIGHT) || below > above;
  return {
    maxHeight: Math.max(0, Math.floor(placeBelow ? below : above)),
    ...(placeBelow ? { top: 'calc(100% + 8px)', bottom: 'auto' } : {}),
  };
}

/** Keep the anchored panel inside the visible conversation, including on resize. */
export function useComposerMenuLayout(open: boolean, panel: RefObject<HTMLDivElement>) {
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
        composerMenuStyle({
          top,
          bottom,
          anchorTop: bounds.top,
          anchorBottom: bounds.bottom,
          wanted: wantedHeight(panel.current),
        }),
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
  }, [open, panel]);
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
