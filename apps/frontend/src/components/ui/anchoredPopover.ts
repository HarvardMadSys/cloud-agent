'use client';

import { useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react';
import { leaveGhost } from '@/lib/exitGhost';
import { hiddenHeight } from '@/lib/geometry';
import { UI_DURATION_ENTER_MS } from '@/lib/motion';

function sameStyle(a: CSSProperties, b: CSSProperties): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]) as Set<keyof CSSProperties>;
  for (const key of keys) if (a[key] !== b[key]) return false;
  return true;
}

/** Before it is measured the popup is fixed, out of flow, and invisible. */
const UNPLACED: CSSProperties = { position: 'fixed', top: 0, left: 0, visibility: 'hidden' };

/** Distance kept from the viewport edges. */
const MARGIN = 8;

/** What a popup asks of `RoomUnder`, in window coordinates. */
export interface RoomAsked {
  /** Who asks: the same popup may ask again as it or the window changes. */
  popup: Element;
  /** What the popup opens under, and the control in it that opened the popup. */
  box: Element;
  trigger: Element;
  /** The popup's whole height, and the least of it that is of use. */
  wanted: number;
  least: number;
  /** The lowest the box may end for a popup of no height. */
  bottom: number;
  /** Called as the box moves, to move the popup with it. */
  moved: () => void;
}

/** A page that makes room for a popup under a box by raising the box while the popup is open. */
export interface RoomUnder {
  /** Returns how far the box has yet to rise. */
  raise: (asked: RoomAsked) => number;
  release: (popup: Element) => void;
}

export interface AnchoredPopoverOptions {
  /** `start` lines its left edge up with the trigger's; `center` puts their middles in line. */
  align?: 'start' | 'center';
  /** Space between the trigger and the popup. */
  gap?: number;
  /** Tallest the popup may be; it scrolls inside beyond this. */
  maxHeight?: number;
  /**
   * With this much room, or a shorter popup's own height, it opens below; with less, on the side
   * with more room.
   */
  preferredHeight?: number;
  /** Fixed popup width; by default at least the trigger's, up to `maxWidth`. */
  width?: number;
  maxWidth?: number;
  /**
   * A box around the trigger that the popup opens above or below, not over. With too little room
   * on both its sides, the popup opens against the trigger instead.
   */
  keepClear?: RefObject<HTMLElement | null>;
  /** With this, the popup always opens under `keepClear`, which rises where the room is short. */
  room?: RoomUnder;
}

/** The part of the page on screen, which a pinch zoom makes smaller than the window. */
function visibleArea() {
  const viewport = window.visualViewport;
  return {
    left0: viewport?.offsetLeft ?? 0,
    top0: viewport?.offsetTop ?? 0,
    viewportWidth: viewport?.width ?? window.innerWidth,
    viewportHeight: viewport?.height ?? window.innerHeight,
  };
}

/**
 * What the popup opens beside: `keep` while the room on one side holds `needed`, or `always` where
 * the page makes that room, else the trigger.
 */
function besideBox(
  trigger: DOMRect,
  keep: HTMLElement | null | undefined,
  needed: number,
  edges: { top: number; bottom: number },
  always: boolean,
): DOMRect {
  const box = keep?.getBoundingClientRect();
  if (!box) return trigger;
  if (always) return box;
  return Math.max(edges.bottom - box.bottom, box.top - edges.top) >= needed ? box : trigger;
}

/** The numbers a placement is worked out from, to tell when they change. */
function anchorKey(rects: DOMRect[], area: ReturnType<typeof visibleArea>): string {
  return [
    ...rects.flatMap((rect) => [rect.left, rect.top, rect.width, rect.height]),
    area.left0,
    area.top0,
    area.viewportWidth,
    area.viewportHeight,
  ]
    .map((value) => Math.round(value * 2) / 2)
    .join(',');
}

/**
 * Whether the box a popup is beside (`keep`, or else its trigger) is somewhere
 * other than `last` has it, which it then records.
 */
function movedSince(
  last: { current: string },
  trigger: DOMRect,
  keep: RefObject<HTMLElement | null> | undefined,
  area: ReturnType<typeof visibleArea>,
): boolean {
  const now = anchorKey([keep?.current?.getBoundingClientRect() ?? trigger], area);
  if (now === last.current) return false;
  last.current = now;
  return true;
}

/**
 * Below whenever `needed` fits, else the side with more room. An open popup keeps its `side` while
 * that still holds, so a list narrowed by search does not jump. The caller forgets the side once
 * the trigger's box moves in the page, so a popup that opened above in a moment with no room
 * below goes below when the room is there.
 */
export function opensBelow(
  room: { below: number; above: number },
  needed: number,
  side: 'below' | 'above' | null,
): boolean {
  const { below, above } = room;
  if (side === 'below' && (below >= needed || below >= above)) return true;
  if (side === 'above' && (above >= needed || above > below)) return false;
  return below >= needed || below >= above;
}

/**
 * Where `align` puts the popup's left edge, moved left where the popup would pass the right edge
 * of the visible area or of the box it is beside.
 */
function leftEdge(
  align: 'start' | 'center',
  trigger: DOMRect,
  clear: DOMRect,
  width: number,
  edges: { left: number; right: number },
): number {
  const inBox = clear !== trigger && clear.width >= width;
  const right = Math.min(edges.right, inBox ? clear.right : Infinity);
  const intended = align === 'center' ? trigger.left + (trigger.width - width) / 2 : trigger.left;
  return Math.max(edges.left, Math.min(intended, right - width));
}

/**
 * Where the popup's box is without the transform of an animation running on
 * it. A popup grows from 96% as it arrives (`ui-pop`), and its drawn box is
 * then smaller than, and offset from, the box its `left` and `top` give it.
 * For a scale and a translate about the transform origin,
 * `drawn = laid out + origin * (1 - scale) + translate`, which this undoes.
 */
function laidOutCorner(element: HTMLElement): { left: number; top: number } {
  const drawn = element.getBoundingClientRect();
  if (typeof element.getAnimations !== 'function' || element.getAnimations().length === 0) {
    return drawn;
  }
  const computed = getComputedStyle(element);
  if (!computed.transform || computed.transform === 'none') return drawn;
  if (typeof DOMMatrixReadOnly === 'undefined') return drawn;
  const matrix = new DOMMatrixReadOnly(computed.transform);
  const [originX = 0, originY = 0] = computed.transformOrigin.split(' ').map(Number.parseFloat);
  return {
    left: drawn.left - originX * (1 - matrix.a) - matrix.e,
    top: drawn.top - originY * (1 - matrix.d) - matrix.f,
  };
}

/** The least and the most the popup's width may be. */
function widthsOf(
  trigger: HTMLElement,
  viewportWidth: number,
  { width, maxWidth }: { width?: number; maxWidth: number },
) {
  const widest = Math.max(0, viewportWidth - MARGIN * 2);
  const least = width ?? Math.max(trigger.getBoundingClientRect().width, 176);
  const minWidth = Math.min(least, widest);
  return { minWidth, maxW: Math.min(width ?? Math.max(maxWidth, minWidth), widest) };
}

/**
 * Asks `room` for the popup's whole height, up to `maxHeight`, under `box`. Answers how far the box
 * has yet to rise: nothing where the page makes no room.
 */
function askForRoom(
  room: RoomUnder | undefined,
  box: HTMLElement | null | undefined,
  popup: HTMLElement,
  sizes: { minWidth: number; maxW: number; width?: number; maxHeight: number },
  asked: Omit<RoomAsked, 'popup' | 'box' | 'wanted'>,
): number {
  if (!room || !box) return 0;
  // Its height is that of its own width, which it does not have before it is first placed.
  popup.style.minWidth = `${sizes.minWidth}px`;
  popup.style.maxWidth = `${sizes.maxW}px`;
  if (sizes.width !== undefined) popup.style.width = `${sizes.minWidth}px`;
  const whole = popup.offsetHeight + hiddenHeight(popup);
  return room.raise({ ...asked, popup, box, wanted: Math.min(sizes.maxHeight, whole) });
}

/** Write a placement to the live element before React's next commit. */
function paint(
  element: HTMLElement,
  next: CSSProperties,
  geometry: {
    minWidth: number;
    maxW: number;
    height: number;
    width?: number;
    /** The point the popup grows from as it arrives: its trigger's side. */
    growsFrom: { x: number; below: boolean };
  },
) {
  const { minWidth, maxW, height, width, growsFrom } = geometry;
  element.style.transformOrigin = `${Math.round(growsFrom.x)}px ${growsFrom.below ? 'top' : 'bottom'}`;
  element.style.position = 'fixed';
  element.style.left = `${next.left as number}px`;
  element.style.top = `${next.top as number}px`;
  element.style.minWidth = `${minWidth}px`;
  element.style.maxWidth = `${maxW}px`;
  element.style.maxHeight = `${height}px`;
  if (width !== undefined) element.style.width = `${minWidth}px`;
  element.style.visibility = 'visible';
}

/**
 * Places a `position: fixed` popup against its trigger, inside the viewport, and follows it while
 * `open`: on scroll, on resize, and wherever else the page's layout moves it. Fixed positioning
 * escapes overflow and dialog clipping without z-index schemes or a scroll lock.
 */
export function useAnchoredPopover(
  open: boolean,
  triggerRef: RefObject<HTMLElement | null>,
  popoverRef: RefObject<HTMLElement | null>,
  {
    align = 'start',
    gap = 4,
    maxHeight = 320,
    preferredHeight = 240,
    width,
    maxWidth = 384,
    keepClear,
    room,
  }: AnchoredPopoverOptions = {},
): CSSProperties {
  const [style, setStyle] = useState<CSSProperties>(UNPLACED);
  const side = useRef<'below' | 'above' | null>(null);
  /** A popup that left `keepClear` for its trigger stays on its trigger. */
  const onTrigger = useRef(false);
  /** Where the box the popup is beside was, in the window, when `side` was chosen. */
  const sideChosenAt = useRef('');

  /** Whether the popup is open as far as the last effect knows. */
  const shown = useRef(false);

  useLayoutEffect(() => {
    if (!open) {
      side.current = null;
      onTrigger.current = false;
      sideChosenAt.current = '';
      setStyle(UNPLACED);
      return;
    }

    /**
     * The popup's containing-block origin, from its landed rect minus its live `left`/`top`.
     * Reading the DOM rather than uncommitted React state keeps a scroll from overshooting by its
     * own delta.
     */
    const origin = () => {
      const element = popoverRef.current;
      if (!element) return { x: 0, y: 0 };
      const landed = laidOutCorner(element);
      return {
        x: landed.left - (Number.parseFloat(element.style.left) || 0),
        y: landed.top - (Number.parseFloat(element.style.top) || 0),
      };
    };

    const place = () => {
      const trigger = triggerRef.current;
      const element = popoverRef.current;
      if (!trigger || !element) return;
      const area = visibleArea();
      const { left0, top0, viewportWidth, viewportHeight } = area;
      const { minWidth, maxW } = widthsOf(trigger, viewportWidth, { width, maxWidth });
      const edges = {
        top: top0 + gap + MARGIN,
        bottom: top0 + viewportHeight - gap - MARGIN,
      };
      const box = keepClear?.current;
      const sizes = { minWidth, maxW, width, maxHeight };
      // Before anything is measured: with reduced motion the box is in its new place at once.
      const toRise = askForRoom(room, box, element, sizes, {
        trigger,
        least: preferredHeight,
        bottom: edges.bottom,
        moved: place,
      });
      const rises = room !== undefined;
      const rect = trigger.getBoundingClientRect();
      // The side and the box are kept for a popup whose own content changes
      // or whose page scrolls (`onScroll`), not for one whose box moved in the
      // page or whose window changed: that is a new layout, placed as if the
      // popup had just opened in it.
      if (movedSince(sideChosenAt, rect, keepClear, area)) {
        side.current = null;
        onTrigger.current = false;
      }
      const needed = Math.min(element.scrollHeight || preferredHeight, preferredHeight);
      const clear = besideBox(rect, onTrigger.current ? null : box, needed, edges, rises);
      onTrigger.current = Boolean(box) && clear === rect;
      const base = origin();

      // Before the first layout, assume the widest it may be.
      const measuredLength = element.offsetWidth || maxW;
      const actual = Math.min(Math.max(measuredLength, minWidth), maxW);
      const intendedLeft = leftEdge(align, rect, clear, actual, {
        left: left0 + MARGIN,
        right: left0 + viewportWidth - MARGIN,
      });

      // The room there is once the box has risen.
      const below = Math.max(0, edges.bottom - clear.bottom + toRise);
      const above = Math.max(0, clear.top - edges.top);
      const placeBelow = rises || opensBelow({ below, above }, needed, side.current);
      side.current = placeBelow ? 'below' : 'above';
      // Whole pixels: a fraction leaves the end of a scrolling list out of view.
      const height = Math.floor(Math.min(maxHeight, placeBelow ? below : above));
      // Always position by `top`: a `bottom` would mix in a stale height.
      const natural = element.offsetHeight || height;
      const intendedTop = placeBelow
        ? clear.bottom + gap
        : clear.top - gap - Math.min(natural, height);
      const next: CSSProperties = {
        position: 'fixed',
        // Whole pixels, so the panel's hairlines are sharp.
        left: Math.round(intendedLeft) - base.x,
        top: Math.round(intendedTop) - base.y,
        minWidth,
        maxWidth: maxW,
        ...(width !== undefined ? { width: minWidth } : {}),
        maxHeight: height,
        visibility: 'visible',
      };
      const growsFrom = {
        x: Math.max(0, Math.min(actual, rect.left + rect.width / 2 - intendedLeft)),
        below: placeBelow,
      };
      // A React update commits after this frame's paint, so write the same values to the live
      // element to avoid lagging a frame behind the scroll.
      paint(element, next, { minWidth, maxW, height, width, growsFrom });
      setStyle((current) => (sameStyle(current, next) ? current : next));
    };
    // The popup's own list scrolling does not move the trigger.
    const scrolled = new Map<Element, [number, number]>();
    const onScroll = (event: Event) => {
      if (event.target instanceof Element && popoverRef.current?.contains(event.target)) {
        scrolled.set(event.target, [event.target.scrollTop, event.target.scrollLeft]);
        return;
      }
      // A scroll moves the box without changing the layout: the popup keeps
      // its side and goes with it.
      const trigger = triggerRef.current;
      if (trigger) {
        movedSince(sideChosenAt, trigger.getBoundingClientRect(), keepClear, visibleArea());
      }
      place();
    };
    place();
    // The trigger and its box also move with no event to say so: a notice
    // arriving above them, a line of text wrapping beside them, an entrance
    // still running. Compare where they are once a frame, and place the popup
    // again when that changed.
    let frame = 0;
    let lastSeen = '';
    const follow = () => {
      const trigger = triggerRef.current;
      if (trigger) {
        const rects = [trigger.getBoundingClientRect()];
        const box = keepClear?.current?.getBoundingClientRect();
        if (box) rects.push(box);
        const seen = anchorKey(rects, visibleArea());
        if (lastSeen && seen !== lastSeen) place();
        lastSeen = seen;
      }
      frame = requestAnimationFrame(follow);
    };
    if (typeof requestAnimationFrame === 'function') frame = requestAnimationFrame(follow);
    // For the popup's exit: by the time this effect is cleaned up React may have taken the popup
    // out of the page (`leaveGhost`).
    const popup = popoverRef.current;
    const parent = popup?.parentNode ?? null;
    const openedAt = performance.now();
    shown.current = true;
    // Content that changes after opening must keep the height bounded.
    const observer =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => place());
    if (popoverRef.current) observer?.observe(popoverRef.current);
    if (triggerRef.current) observer?.observe(triggerRef.current);
    if (keepClear?.current) observer?.observe(keepClear.current);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', onScroll, true);
    window.visualViewport?.addEventListener('resize', place);
    window.visualViewport?.addEventListener('scroll', place);
    // A dialog's panel is a containing block for the popup only while its own
    // entrance moves it, so a popup opened during that is placed again once
    // any entrance on the page has finished.
    const onSettled = (event: Event) => {
      if (event.target !== popoverRef.current) place();
    };
    document.addEventListener('animationend', onSettled, true);
    return () => {
      shown.current = false;
      if (popup) {
        room?.release(popup);
        // The popup fades out as a copy, unless this effect only ran again
        // with the popup still open.
        leaveGhost(popup, {
          parent,
          scrolled,
          arrived: (performance.now() - openedAt) / UI_DURATION_ENTER_MS,
          when: () => !shown.current || !popup.isConnected,
        });
      }
      if (frame) cancelAnimationFrame(frame);
      document.removeEventListener('animationend', onSettled, true);
      observer?.disconnect();
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', onScroll, true);
      window.visualViewport?.removeEventListener('resize', place);
      window.visualViewport?.removeEventListener('scroll', place);
    };
  }, [
    open,
    triggerRef,
    popoverRef,
    align,
    gap,
    maxHeight,
    preferredHeight,
    width,
    maxWidth,
    keepClear,
    room,
  ]);

  return style;
}

/**
 * Where a popup opened from `trigger` is rendered: inside the nearest modal dialog or
 * `data-popover-host`, whose focus and click handling then contain it (outside an open `<dialog>`
 * it would be inert), else the body.
 */
export function popoverContainer(trigger: HTMLElement | null): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  return (
    trigger?.closest<HTMLElement>('[aria-modal="true"], dialog[open], [data-popover-host]') ??
    document.body
  );
}

/** The language the page marks around a trigger; a portalled menu leaves that `lang`. */
export function pageLanguage(trigger: HTMLElement | null): string | undefined {
  return trigger?.closest('[lang]')?.getAttribute('lang') ?? undefined;
}

/** Scroll only the list to show an option, so a menu never moves the page. */
export function keepInView(list: HTMLElement | null, option: HTMLElement | null) {
  const viewport = list?.getBoundingClientRect();
  if (!list || !option || !viewport) return;
  const bounds = option.getBoundingClientRect();
  if (bounds.top < viewport.top) list.scrollTop -= viewport.top - bounds.top;
  else if (bounds.bottom > viewport.bottom) list.scrollTop += bounds.bottom - viewport.bottom;
}
