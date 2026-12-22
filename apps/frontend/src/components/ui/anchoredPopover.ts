'use client';

import { useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from 'react';
import { leaveGhost } from '@/lib/exitGhost';
import { UI_DURATION_ENTER_MS } from '@/lib/motion';

function sameStyle(a: CSSProperties, b: CSSProperties): boolean {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]) as Set<keyof CSSProperties>;
  for (const key of keys) if (a[key] !== b[key]) return false;
  return true;
}

/** Before it is measured the popup is fixed, out of flow, and invisible. */
const UNPLACED: CSSProperties = { position: 'fixed', top: 0, left: 0, visibility: 'hidden' };

export interface AnchoredPopoverOptions {
  /** Space between the trigger and the popup. */
  gap?: number;
  /** Distance kept from the viewport edges. */
  margin?: number;
  /** Tallest the popup may be; it scrolls inside beyond this. */
  maxHeight?: number;
  /**
   * The room the popup asks for underneath: with that much, or with all of a
   * shorter popup's own height, it opens below. With less it opens above if
   * there is more room there.
   */
  preferredHeight?: number;
  /** Fixed popup width; by default at least the trigger's, up to `maxWidth`. */
  width?: number;
  maxWidth?: number;
  /**
   * A box around the trigger that the popup opens above or below, not over,
   * such as the composer a control sits in. The popup still lines up with the
   * trigger's left edge, moved left where it would pass the box's right edge,
   * and follows the box as it grows. In a window too
   * short for the popup on either side of the box, it opens against the
   * trigger and covers part of the box instead.
   */
  keepClear?: RefObject<HTMLElement | null>;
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
 * What the popup opens above or below: `keep` while the room on one of its
 * sides, between `edges`, holds `needed`, and otherwise the trigger.
 */
function besideBox(
  trigger: DOMRect,
  keep: HTMLElement | null | undefined,
  needed: number,
  edges: { top: number; bottom: number },
): DOMRect {
  const box = keep?.getBoundingClientRect();
  if (!box) return trigger;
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
 * Whether the popup opens below. Below is where a popup is looked for, so it
 * goes there whenever `needed` fits, and otherwise on the side with more
 * room. An open popup stays on its side (`side`) while that still holds: its
 * content changing height, as a search narrows a list, must not move it
 * across its trigger. The caller forgets the side once the trigger or its box
 * moves, so a popup that opened above in a moment with no room below goes
 * below when the room is there.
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
 * The popup's left edge: its trigger's, moved left where a popup `width` wide
 * would pass the right edge of the visible area (`edges`), or of the box it
 * is beside (`clear`) when that box is wide enough to hold it.
 */
function leftEdge(
  trigger: DOMRect,
  clear: DOMRect,
  width: number,
  edges: { left: number; right: number },
): number {
  const inBox = clear !== trigger && clear.width >= width;
  const right = Math.min(edges.right, inBox ? clear.right : Infinity);
  return Math.max(edges.left, Math.min(trigger.left, right - width));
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
 * Places a `position: fixed` popup against its trigger: below it when it
 * fits there (`preferredHeight`), else on the side with more room, never
 * wider or taller than the viewport, and
 * moved back inside it when the trigger is near an edge. Follows the trigger
 * while `open`, on scroll (of any ancestor), on resize, and wherever else the
 * page's layout moves it.
 *
 * Fixed positioning lets the popup escape a table's overflow or a dialog's
 * clipping without a global z-index scheme or a scroll lock.
 */
export function useAnchoredPopover(
  open: boolean,
  triggerRef: RefObject<HTMLElement | null>,
  popoverRef: RefObject<HTMLElement | null>,
  {
    gap = 4,
    margin = 8,
    maxHeight = 320,
    preferredHeight = 240,
    width,
    maxWidth = 384,
    keepClear,
  }: AnchoredPopoverOptions = {},
): CSSProperties {
  const [style, setStyle] = useState<CSSProperties>(UNPLACED);
  /** The side an open popup is on, which it keeps while it can. */
  const side = useRef<'below' | 'above' | null>(null);
  /** An open popup that left `keepClear` for its trigger stays on its trigger. */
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
     * Find the popup's containing-block origin from what is actually in the
     * DOM, never from a position a React update has not committed yet:
     * `rect = origin + style coordinate` for a fixed box, so subtracting its
     * current `left`/`top` gives the origin exactly. A scroll event can then
     * re-place without mistaking its own uncommitted delta for an ancestor
     * transform (which caused a full-delta overshoot on every wheel step).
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
      const rect = trigger.getBoundingClientRect();
      const area = visibleArea();
      const { left0, top0, viewportWidth, viewportHeight } = area;
      // The side and the box are kept for a popup whose own content changes
      // or whose page scrolls (`onScroll`), not for one whose box moved in the
      // page or whose window changed: that is a new layout, placed as if the
      // popup had just opened in it.
      if (movedSince(sideChosenAt, rect, keepClear, area)) {
        side.current = null;
        onTrigger.current = false;
      }
      // A popup shorter than `preferredHeight` needs only its own height.
      const needed = Math.min(element.scrollHeight || preferredHeight, preferredHeight);
      const clear = besideBox(rect, onTrigger.current ? null : keepClear?.current, needed, {
        top: top0 + gap + margin,
        bottom: top0 + viewportHeight - gap - margin,
      });
      onTrigger.current = Boolean(keepClear?.current) && clear === rect;
      const base = origin();

      const widest = Math.max(0, viewportWidth - margin * 2);
      const minWidth = Math.min(width ?? Math.max(rect.width, 176), widest);
      const maxW = Math.min(width ?? Math.max(maxWidth, minWidth), widest);
      // The popup's own width once its content is laid out, to keep it on
      // screen; before the first layout, assume the widest it may be.
      const measuredLength = element.offsetWidth || maxW;
      const actual = Math.min(Math.max(measuredLength, minWidth), maxW);
      const intendedLeft = leftEdge(rect, clear, actual, {
        left: left0 + margin,
        right: left0 + viewportWidth - margin,
      });

      const below = Math.max(0, top0 + viewportHeight - clear.bottom - gap - margin);
      const above = Math.max(0, clear.top - top0 - gap - margin);
      const placeBelow = opensBelow({ below, above }, needed, side.current);
      side.current = placeBelow ? 'below' : 'above';
      // Whole pixels: a trigger can sit on a fraction of one, and a panel that
      // tall leaves the end of its scrolling list a fraction out of view.
      const height = Math.floor(Math.min(maxHeight, placeBelow ? below : above));
      // Measure the natural height against the available one. Always position
      // by `top`: one coordinate makes the containing-block origin exact,
      // where a `bottom` would mix in a stale height.
      const natural = element.offsetHeight || height;
      const intendedTop = placeBelow
        ? clear.bottom + gap
        : clear.top - gap - Math.min(natural, height);
      // The first placement is made while the panel is still hidden, so the
      // corrected position and visibility commit together before any paint.
      const next: CSSProperties = {
        position: 'fixed',
        left: intendedLeft - base.x,
        top: intendedTop - base.y,
        minWidth,
        maxWidth: maxW,
        ...(width !== undefined ? { width: minWidth } : {}),
        maxHeight: height,
        visibility: 'visible',
      };
      // Paint this frame. A scroll event fires before the frame's paint, but a
      // React state update commits in a later task; writing the same values to
      // the live element closes that one-frame follow lag without a loop. The
      // state below keeps React's model identical, so later renders are no-ops.
      const growsFrom = {
        x: Math.max(0, Math.min(actual, rect.left + rect.width / 2 - intendedLeft)),
        below: placeBelow,
      };
      paint(element, next, { minWidth, maxW, height, width, growsFrom });
      setStyle((current) => (sameStyle(current, next) ? current : next));
    };
    // The page or a container scrolling moves the trigger; the popup's own
    // list scrolling does not, and re-placing then would only churn.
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
    // What the popup's exit needs, kept while it is open: by the time this
    // effect is cleaned up React may already have taken the popup out of the
    // page (`leaveGhost`).
    const popup = popoverRef.current;
    const parent = popup?.parentNode ?? null;
    const openedAt = typeof performance === 'undefined' ? 0 : performance.now();
    shown.current = true;
    // Async options, a late search field or a wrapping label change the
    // popup's size after it opens; follow it so the height stays bounded.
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
    gap,
    margin,
    maxHeight,
    preferredHeight,
    width,
    maxWidth,
    keepClear,
  ]);

  return style;
}

/**
 * Where a popup opened from `trigger` should be rendered: inside the nearest
 * modal dialog (so the dialog's focus and click handling still contain it),
 * else the body. A native `<dialog>` opened with `showModal()` is modal
 * without an `aria-modal` attribute, and it sits in the top layer with the
 * rest of the page inert, so a popup portalled to the body would open hidden
 * behind it and could not be clicked. A non-modal popover that holds pickers
 * of its own marks itself `data-popover-host`, so their menus open inside it
 * and a press in one is not a press outside it. Cloud Agent themes through
 * the `.dark` class, so a portalled menu keeps the page's tokens without a
 * separate wrapper.
 */
export function popoverContainer(trigger: HTMLElement | null): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  return (
    trigger?.closest<HTMLElement>('[aria-modal="true"], dialog[open], [data-popover-host]') ??
    document.body
  );
}

/**
 * The language the page marks around a trigger. Its menu is portalled out of
 * the page, and so out of that `lang`: the menu's list says it itself.
 */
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
