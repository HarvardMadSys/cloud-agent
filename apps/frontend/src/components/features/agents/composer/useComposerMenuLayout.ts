'use client';

import { useContext, useLayoutEffect, useState, type CSSProperties, type RefObject } from 'react';
import { safeInset } from '@/lib/windowEdges';
import { ComposerRoom, USABLE_HEIGHT } from './composerFrame';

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
  /** The page makes the room under the box: the list goes there whatever the room. */
  under?: boolean;
}

/**
 * Where the command list goes: under the box when it has room there, as the composer's popovers do
 * (`useComposerPlacement`); else on the side with more room. It stays beside the box and never
 * draws over the line being typed.
 */
export function composerMenuStyle(room: ComposerMenuRoom): CSSProperties {
  const above = room.anchorTop - room.top - 8;
  const below = room.bottom - room.anchorBottom - 8;
  const placeBelow = room.under || below >= Math.min(room.wanted, USABLE_HEIGHT) || below > above;
  return {
    maxHeight: Math.max(0, Math.floor(placeBelow ? below : above)),
    ...(placeBelow ? { top: 'calc(100% + 8px)', bottom: 'auto' } : {}),
  };
}

/** Keep the anchored panel inside the visible conversation, including on resize. */
export function useComposerMenuLayout(open: boolean, panel: RefObject<HTMLDivElement>) {
  const [style, setStyle] = useState<CSSProperties>();
  const room = useContext(ComposerRoom);
  useLayoutEffect(() => {
    if (!open) return;
    const list = panel.current;
    const anchor = list?.offsetParent;
    if (!list || !(anchor instanceof HTMLElement)) return;
    function update() {
      const viewport = window.visualViewport;
      let top = (viewport?.offsetTop ?? 0) + 8;
      const end = (viewport?.offsetTop ?? 0) + (viewport?.height ?? window.innerHeight);
      let bottom = end - safeInset('bottom') - 8;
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
      const wanted = wantedHeight(list);
      // The list is in the box and moves with it; only its height follows. The box is its own row
      // of controls here: the line being typed stays in view.
      const toRise =
        room?.raise({
          popup: list!,
          box: anchor!,
          trigger: anchor!,
          wanted,
          least: USABLE_HEIGHT,
          bottom: bottom - 8,
          moved: update,
        }) ?? 0;
      const bounds = anchor!.getBoundingClientRect();
      const next = composerMenuStyle({
        top,
        bottom,
        anchorTop: bounds.top - toRise,
        anchorBottom: bounds.bottom - toRise,
        wanted,
        under: Boolean(room),
      });
      // The same in every frame of a rise, which then draws nothing again.
      setStyle((now) => (now?.maxHeight === next.maxHeight && now?.top === next.top ? now : next));
    }
    update();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(anchor);
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, true);
    window.visualViewport?.addEventListener('resize', update);
    return () => {
      room?.release(list);
      observer?.disconnect();
      window.removeEventListener('resize', update);
      window.removeEventListener('scroll', update, true);
      window.visualViewport?.removeEventListener('resize', update);
    };
  }, [open, panel, room]);
  return style;
}

/** The height a panel would take unconstrained, what a scrolling child hides included. */
function wantedHeight(panel: HTMLElement | null): number {
  if (!panel) return 0;
  let height = panel.scrollHeight;
  for (const child of Array.from(panel.children)) {
    height += Math.max(0, child.scrollHeight - child.clientHeight);
  }
  return height;
}
