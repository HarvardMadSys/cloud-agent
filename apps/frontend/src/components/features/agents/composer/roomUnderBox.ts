'use client';

import { useEffect, useRef } from 'react';
import type { RoomAsked, RoomUnder } from '@/components/ui/anchoredPopover';
import {
  UI_DURATION_EXIT_MS,
  UI_DURATION_SMOOTH_MS,
  UI_SPRING_SMOOTH,
  motionAllowed,
  springAt,
} from '@/lib/motion';

/** Kept over what has risen to the top of the pane. */
const GAP_OVER = 8;
/** How long after a finger is lifted its click may still come. */
const CLICK_MS = 80;

/** A popup under the box, in window coordinates with the box at rest. */
interface Rise {
  /** The room under the box. */
  free: number;
  /** The popup's whole height, and the least of it that is of use. */
  wanted: number;
  least: number;
  /** How far the box, and the row its controls are in, are from the top of the pane. */
  boxOver: number;
  rowOver: number;
  /** How far the box has risen for this popup already, in this window. */
  risen: number;
}

/**
 * How far the box rises. Not at all where the popup has the least it needs. Else as far as shows
 * the popup whole with the box in view; and in a window too short for that, on until the popup has
 * its least, with the row of controls still in view. While the popup is open and the window keeps
 * its size, it never goes back.
 */
export function riseFor({ free, wanted, least, boxOver, rowOver, risen }: Rise): number {
  const needed = Math.min(wanted, least);
  if (!risen && free >= needed) return 0;
  let rise = Math.min(wanted - free, boxOver);
  if (free + rise < needed) rise = Math.min(needed - free, rowOver);
  return Math.max(risen, Math.ceil(rise), 0);
}

/** A popup that is open under the box. */
interface Open {
  /** How far the box rises for it. */
  rise: number;
  /** The window it was measured in: in another one, the rise is worked out anew. */
  area: string;
  moved: () => void;
}

/**
 * Raises New task's column while a popover of the box is open, where the popover would not fit
 * under the box, and lowers it afterwards. The column is offset, not scrolled, so no scrollbar
 * comes and the reader's place in the page is kept. It is not a transform, which would take the
 * window's place for what is fixed inside the column.
 *
 * Two may be open at once, such as the command list and the run settings. The box then rises for
 * the one that needs more, and when that one closes it goes back to what the other needs.
 */
export function createRoom() {
  /** The column the box is in, once a popup has asked. */
  let column: HTMLElement | null = null;
  let at = 0;
  let target = 0;
  const open = new Map<Element, Open>();
  /** The popup that is asking. It places itself once it has its answer. */
  let asking: Element | null = null;
  let frame = 0;
  let timer = 0;
  let pressed = false;
  /** The box moves once a press is over: a popup has closed under it, or needs more room. */
  let afterPress = false;
  /**
   * Places the popups again as what they hold changes. One that got just the room it asked for
   * keeps its size when more comes into it, such as a list that was downloading. Made for the
   * first popup: the server has no observer.
   */
  let contents: MutationObserver | null = null;

  const draw = (offset: number) => {
    at = offset;
    if (column) column.style.top = offset ? `${-offset}px` : '';
    // In the same frame, so the popups and the box move as one.
    open.forEach(({ moved }, popup) => {
      if (popup !== asking) moved();
    });
  };

  const needed = () => Math.max(0, ...Array.from(open.values(), ({ rise }) => rise));

  const moveTo = (to: number) => {
    if (to === target && (frame || at === to)) return;
    target = to;
    cancelAnimationFrame(frame);
    frame = 0;
    if (!column || !motionAllowed(column)) {
      draw(to);
      return;
    }
    const from = at;
    const started = performance.now();
    const step = (now: number) => {
      const done = Math.max(0, (now - started) / UI_DURATION_SMOOTH_MS);
      frame = done < 1 ? requestAnimationFrame(step) : 0;
      // Whole pixels: a fraction blurs the box's hairlines.
      draw(done < 1 ? Math.round(from + (to - from) * springAt(UI_SPRING_SMOOTH, done)) : to);
    };
    frame = requestAnimationFrame(step);
  };

  const settle = () => {
    timer = 0;
    afterPress = pressed;
    if (!afterPress) moveTo(needed());
  };
  const wait = (ms: number) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(settle, ms);
  };

  /**
   * Whether the box waits with what a popup that was open already asks for, in the `same` window.
   * It is not lowered while another that closed still fades, nor raised under a press by what
   * comes into the popup: what is pressed would move before its click.
   */
  const stays = (same: boolean) => {
    const more = needed() > target;
    if (more && pressed) afterPress = true;
    return more ? same && afterPress : needed() < target && (timer > 0 || afterPress);
  };

  const room: RoomUnder = {
    raise({ popup, box, trigger, wanted, least, bottom, moved }: RoomAsked) {
      column = box.closest<HTMLElement>('.ui-new-task-column');
      const pane = column?.parentElement?.parentElement;
      if (!pane) return 0;
      const top = Math.max(pane.getBoundingClientRect().top, window.visualViewport?.offsetTop ?? 0);
      const rect = box.getBoundingClientRect();
      // The project's popovers open under the row below the task box, which stays in view too.
      const task = column?.querySelector('.ui-composer') ?? box;
      const over = (edge: number) => edge + at - top - GAP_OVER;
      const area = [top, bottom, pane.clientWidth].join();
      const before = open.get(popup);
      const same = before?.area === area;
      if (!before) {
        contents ??= new MutationObserver(() => open.forEach(({ moved: place }) => place()));
        contents.observe(popup, { childList: true, subtree: true });
      }
      const rise = riseFor({
        free: bottom - rect.bottom - at,
        wanted,
        least,
        boxOver: over(task.getBoundingClientRect().top),
        rowOver: over(trigger.getBoundingClientRect().top),
        risen: same ? Math.min(before.rise, target) : 0,
      });
      open.set(popup, { rise, area, moved });
      if (!before || !stays(same)) {
        window.clearTimeout(timer);
        timer = 0;
        afterPress = false;
        const outer = asking;
        asking = popup;
        moveTo(needed());
        asking = outer;
      }
      return target - at;
    },
    release(popup) {
      if (!open.delete(popup)) return;
      if (!open.size) contents?.disconnect();
      // Once the popup has faded, so that the box does not pass under it. Not under a press: what
      // is pressed would move before its click.
      if (needed() < Math.max(target, at)) wait(UI_DURATION_EXIT_MS);
    },
  };

  const watch = () => {
    const press = () => {
      pressed = true;
    };
    const lift = () => {
      pressed = false;
      if (afterPress) wait(CLICK_MS);
    };
    window.addEventListener('pointerdown', press, true);
    window.addEventListener('pointerup', lift, true);
    window.addEventListener('pointercancel', lift, true);
    // Its menu may take the press and never say that it is over.
    window.addEventListener('contextmenu', lift, true);
    return () => {
      window.removeEventListener('pointerdown', press, true);
      window.removeEventListener('pointerup', lift, true);
      window.removeEventListener('pointercancel', lift, true);
      window.removeEventListener('contextmenu', lift, true);
      contents?.disconnect();
      cancelAnimationFrame(frame);
      frame = 0;
      window.clearTimeout(timer);
      timer = 0;
    };
  };

  return { room, watch };
}

/**
 * The room under New task's box, for the popovers of its controls (`useComposerPlacement`). The
 * page hands it to its frame, whose outline in the shell has no use for it.
 */
export function useRoomUnderBox(): RoomUnder {
  const made = useRef<ReturnType<typeof createRoom> | null>(null);
  made.current ??= createRoom();
  useEffect(() => made.current?.watch(), []);
  return made.current.room;
}
