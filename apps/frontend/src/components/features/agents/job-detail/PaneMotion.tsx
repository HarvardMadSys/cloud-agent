'use client';

// How the panes beside the conversation open and close: the workspace, the
// step inspector, the to-dos and subagents pane, and the subagent pane.
//
// The page is laid out once, with the result. A pane that opened then slides
// in from the right edge and fades in; the conversation, its composer with it,
// slides from where it was to where it now is; and a pane that closed fades
// out where it stood, over the conversation coming back (`leaveInPlace`). Full
// screen fades the pane in at its new size. Everything starts from what is
// drawn at that moment, so opening and closing in quick succession turns round
// rather than starting over. Only transforms and opacity are animated, so a
// terminal, a resizer and the header measure the final sizes from the start.
//
// With reduced motion nothing moves, and a pane still fades.

import { useCallback, useEffect, useRef } from 'react';
import { AroundChange } from '@/lib/aroundChange';
import { drawnNow, leaveInPlace, type Drawn, type Leaving } from '@/lib/leaveInPlace';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_FAST_MS,
  UI_DURATION_SMOOTH_MS,
  UI_EASE,
  UI_SHIFT_LG_PX,
  UI_SPRING_SMOOTH,
} from '@/lib/motion';
import type { JobDetailPanels } from './useJobDetailPanels';

/** Names a pane of the row, so that this finds it: a child of the row, whose value is its name. */
const SIDE_PANE = 'data-side-pane';
/** Marks the conversation's scroller. Its one child is the column that slides. */
const CONVERSATION = 'data-conversation';
/** While the conversation slides, what is drawn past the scroller's edge does not scroll it. */
const GLIDING = 'data-gliding-x';

/** A pane beside the conversation, a sheet over the page, or the whole window. */
type Place = 'beside' | 'sheet' | 'full';

interface SeenPane extends Drawn {
  place: Place;
  /** Whether it was still on its way in or out. */
  moving: boolean;
}

interface Seen {
  scope: string;
  view: string;
  panes: Map<string, SeenPane>;
  /** Where the conversation's column was drawn from. */
  column: number | null;
}

/** The task's page the panes are beside. Another task, or another view, is not slid into. */
interface PanePage {
  scope: string;
  view: string;
}

function placeOf(pane: HTMLElement): Place {
  if (pane.dataset.fullScreen !== undefined) return 'full';
  return getComputedStyle(pane).position === 'fixed' ? 'sheet' : 'beside';
}

/** The column, or a part of it, taller than this many views is slid by what is in it. */
const TALL_VIEWS = 2;

interface Glide {
  scroller: HTMLElement;
  parts: HTMLElement[];
  animations: Animation[];
  /** What was too tall to slide itself, and may cut what slides in it (`overflow-clip-margin`). */
  opened: HTMLElement[];
}

/** How far right a slide has `part`. It is not a `transform`: a row's own glide uses that. */
function slidBy(part: HTMLElement): number {
  return Number.parseFloat(getComputedStyle(part).translate) || 0;
}

/**
 * What of `parent` slides: its parts in view, and in one much taller than the view, the parts of
 * that. The browser paints all of what it moves, so sliding a long transcript whole costs a frame.
 * Null where `parent` can only move whole, as a long paragraph.
 */
function partsInView(
  parent: HTMLElement,
  view: DOMRect,
  opened: HTMLElement[],
): HTMLElement[] | null {
  const parts: HTMLElement[] = [];
  for (const node of parent.childNodes) {
    if (node.nodeType === Node.TEXT_NODE && node.nodeValue?.trim()) return null;
    if (!(node instanceof HTMLElement)) continue;
    const box = node.getBoundingClientRect();
    if (box.height === 0 || box.bottom <= view.top || box.top >= view.bottom) continue;
    if (getComputedStyle(node).display === 'inline') return null;
    const inner = isTall(box, view) ? partsInView(node, view, opened) : null;
    if (inner) opened.push(node);
    parts.push(...(inner ?? [node]));
  }
  return parts;
}

function isTall(box: DOMRect, view: DOMRect): boolean {
  return box.height > view.height * TALL_VIEWS;
}

/** The motion of one row of panes: what is moving in it, and each turn to a new state. */
class PaneMotionController {
  private readonly entering = new Map<HTMLElement, Animation[]>();
  private readonly leaving = new Map<string, Leaving>();
  private glide: Glide | null = null;
  /** The slide waiting for the page to be laid out, and where the column was drawn before it. */
  private due: { from: number; observer: ResizeObserver } | null = null;

  constructor(private readonly row: HTMLElement) {}

  private column(): HTMLElement | null {
    const column = this.row.querySelector(`[${CONVERSATION}]`)?.firstElementChild;
    return column instanceof HTMLElement ? column : null;
  }

  private panes(): HTMLElement[] {
    return [...this.row.querySelectorAll<HTMLElement>(`:scope > [${SIDE_PANE}]`)];
  }

  look({ scope, view }: PanePage): Seen | null {
    if (!fadeAllowed(this.row) || document.visibilityState === 'hidden') return null;
    const panes = new Map<string, SeenPane>();
    for (const pane of this.panes()) {
      const name = pane.getAttribute(SIDE_PANE) ?? '';
      // The workspace is hidden rather than taken out of the page.
      const drawn = drawnNow(pane, name !== 'workspace');
      if (!drawn) continue;
      const moving = this.leaving.has(name) || this.entering.has(pane);
      panes.set(name, { ...drawn, place: placeOf(pane), moving });
    }
    return { scope, view, panes, column: this.columnLeft() };
  }

  /** Where the conversation's column is drawn. */
  private columnLeft(): number | null {
    if (this.due) return this.due.from;
    const column = this.column();
    if (!column) return null;
    const [part] = this.glide?.parts ?? [];
    const { left } = column.getBoundingClientRect();
    return part && part !== column ? left + slidBy(part) : left;
  }

  /** The panes the page now has open, by name, without one there only to be seen leaving. */
  private shown(seen: Seen): Map<string, HTMLElement> {
    const shown = new Map<string, HTMLElement>();
    for (const pane of this.panes()) {
      const name = pane.getAttribute(SIDE_PANE) ?? '';
      const putBack = this.leaving.get(name)?.putBack && pane === seen.panes.get(name)?.element;
      if (!pane.hidden && !putBack) shown.set(name, pane);
    }
    return shown;
  }

  turn(seen: Seen, { scope, view }: PanePage) {
    if (seen.scope !== scope) {
      this.stop();
      return;
    }
    const shown = this.shown(seen);
    // First what left: nothing may measure the page before it is drawn again.
    for (const [name, was] of seen.panes) {
      if (!shown.has(name) && !this.leaving.has(name)) this.leave(name, was);
    }
    for (const [name, pane] of shown) {
      const was = seen.panes.get(name);
      const returning = this.leaving.get(name);
      returning?.end();
      // A sheet that opened as this one left may have made it inert, and give
      // that back as it closes.
      pane.removeAttribute('inert');
      if (!was || returning) this.enter(pane, was);
      else if (was.place !== placeOf(pane)) this.crossfade(pane, was);
    }
    this.settleColumn();
    if (seen.view === view && seen.column !== null) this.slide(seen.column);
  }

  private track(pane: HTMLElement, animations: Animation[]) {
    this.entering.set(pane, animations);
    const settle = () => {
      if (this.entering.get(pane) === animations) this.entering.delete(pane);
    };
    void Promise.allSettled(animations.map((animation) => animation.finished)).then(settle);
  }

  private cancelEntrance(pane: HTMLElement) {
    this.entering.get(pane)?.forEach((animation) => animation.cancel());
    this.entering.delete(pane);
  }

  private fade(pane: HTMLElement, from: number): Animation {
    const duration = motionAllowed(pane) ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS;
    return pane.animate([{ opacity: from }, { opacity: 1 }], { duration, easing: UI_EASE });
  }

  private enter(pane: HTMLElement, was: SeenPane | undefined) {
    this.cancelEntrance(pane);
    // The seam beside it comes with it. A pane turned round has one already drawn in it.
    const seam = pane.previousElementSibling;
    const parts = [pane];
    if (seam instanceof HTMLElement && seam.getAttribute('role') === 'separator') parts.push(seam);
    const from = was?.opacity ?? 0;
    const animations = parts.map((part) => this.fade(part, from));
    if (motionAllowed(pane)) {
      const x = was?.x ?? UI_SHIFT_LG_PX;
      for (const part of parts) {
        animations.push(
          part.animate([{ transform: `translateX(${x}px)` }, { transform: 'translateX(0)' }], {
            duration: UI_DURATION_SMOOTH_MS,
            easing: UI_SPRING_SMOOTH,
          }),
        );
      }
    }
    this.track(pane, animations);
  }

  /** To or from full screen: the pane has its new size at once, and fades in at it. */
  private crossfade(pane: HTMLElement, was: SeenPane) {
    this.cancelEntrance(pane);
    this.track(pane, [this.fade(pane, was.moving ? was.opacity : 0)]);
  }

  private leave(name: string, was: SeenPane) {
    this.cancelEntrance(was.element);
    const beside = was.place === 'beside';
    const leaving = leaveInPlace(was, {
      position: 'fixed',
      // A pane as large as the window would bare the page along its edge.
      shift: was.place !== 'full' ? UI_SHIFT_LG_PX - was.x : 0,
      // Over the composer, which stays above the transcript; a sheet stays over the page.
      zIndex: beside ? 10 : 40,
      // The seam that drew the edge is gone.
      style: beside ? { boxShadow: '-1px 0 0 rgb(var(--ui-border))' } : undefined,
      onEnd: () => {
        if (this.leaving.get(name) === leaving) this.leaving.delete(name);
      },
    });
    this.leaving.set(name, leaving);
  }

  /**
   * Slides the column from where it was drawn. A tall one waits for the transcript to put its
   * reader back (`useConversationScroll`, whose observer was made earlier and so answers first),
   * still before the paint: only then is it known what is in view.
   */
  private slide(from: number) {
    const column = this.column();
    const scroller = column?.parentElement;
    if (!column || !scroller || !motionAllowed(column)) return;
    const tall = isTall(column.getBoundingClientRect(), scroller.getBoundingClientRect());
    if (!tall || typeof ResizeObserver === 'undefined') {
      this.slideColumn(column, scroller, from);
      return;
    }
    const observer = new ResizeObserver(() => {
      observer.disconnect();
      this.due = null;
      this.slideColumn(column, scroller, from);
    });
    this.due = { from, observer };
    observer.observe(column);
  }

  private slideColumn(column: HTMLElement, scroller: HTMLElement, from: number) {
    const box = column.getBoundingClientRect();
    const by = from - box.left;
    // A popup open in the column is placed against the window, which a column
    // with a transform would take the place of.
    if (Math.abs(by) < 1 || column.querySelector('[aria-haspopup][aria-expanded="true"]')) return;
    const opened: HTMLElement[] = [];
    const view = scroller.getBoundingClientRect();
    const inner = isTall(box, view) ? partsInView(column, view, opened) : null;
    const parts = inner ?? [column];
    const animations = parts.map((part) =>
      part.animate([{ translate: `${by}px` }, { translate: '0px' }], {
        duration: UI_DURATION_SMOOTH_MS,
        easing: UI_SPRING_SMOOTH,
      }),
    );
    const glide = { scroller, parts, animations, opened };
    this.glide = glide;
    scroller.setAttribute(GLIDING, '');
    for (const part of opened) part.style.setProperty('overflow-clip-margin', '100vw');
    // What floats over the column keeps to the scroller's edges, and its place there is new.
    for (const layer of scroller.parentElement?.children ?? []) {
      if (layer !== scroller) this.fade(layer as HTMLElement, 0);
    }
    // The reader's own scrolling brings in parts that are not sliding.
    const settle = () => this.settleColumn();
    scroller.addEventListener('wheel', settle, { passive: true, once: true });
    scroller.addEventListener('touchmove', settle, { passive: true, once: true });
    void Promise.allSettled(animations.map((animation) => animation.finished)).then(() => {
      scroller.removeEventListener('wheel', settle);
      scroller.removeEventListener('touchmove', settle);
      if (this.glide === glide) this.settleColumn();
    });
  }

  private settleColumn() {
    this.due?.observer.disconnect();
    this.due = null;
    const glide = this.glide;
    this.glide = null;
    if (!glide) return;
    glide.scroller.removeAttribute(GLIDING);
    for (const part of glide.opened) part.style.removeProperty('overflow-clip-margin');
    for (const animation of glide.animations) animation.cancel();
  }

  /**
   * Ends what moves `target`, before it opens something. A popup is placed
   * against the window, and an ancestor with a transform would take the
   * window's place for as long as it moved.
   */
  settleAround(target: Element) {
    if (this.column()?.contains(target)) this.settleColumn();
    for (const pane of [...this.entering.keys()]) {
      if (pane.contains(target)) this.cancelEntrance(pane);
    }
  }

  /** Ends everything where it was going. */
  stop() {
    this.settleColumn();
    for (const pane of [...this.entering.keys()]) this.cancelEntrance(pane);
    for (const leaving of [...this.leaving.values()]) leaving.end();
  }
}

/** Draws the panes of the row it is in. It goes first in that row (`AroundChange`). */
export function PaneMotion({
  panels,
  showingSubagent,
  activityVisible,
  subagentsVisible,
  loading,
}: {
  panels: Pick<
    JobDetailPanels,
    'workspaceScope' | 'tab' | 'workspaceOpen' | 'workspaceFullScreen' | 'inspector' | 'wideLayout'
  >;
  /** Chat shows a subagent's own conversation. */
  showingSubagent: boolean;
  activityVisible: boolean;
  subagentsVisible: boolean;
  /** The task's events are still being read. */
  loading: boolean;
}) {
  const scope = panels.workspaceScope;
  const view = showingSubagent ? 'subagent' : panels.tab;
  /** The panes a reader opens, and the one that shows by itself once there are subagents. */
  const asked = [
    panels.workspaceOpen,
    panels.workspaceFullScreen,
    panels.inspector !== null,
    activityVisible,
  ].join();
  const mark = useRef<HTMLSpanElement>(null);
  const controller = useRef<PaneMotionController | null>(null);
  const now = { scope, view, asked, loading, wide: panels.wideLayout };
  const page = useRef(now);
  page.current = now;
  /** The page as last drawn, which `before` still finds and `after` no longer does. */
  const drawn = useRef(now);
  // Chat closes the inspector just after it shows (`useJobDetailPanels`). Until then the page is
  // still on its way from the last view, and the conversation was never drawn beside the inspector.
  const arriving = panels.tab === 'chat' && panels.inspector !== null;
  useEffect(() => {
    drawn.current = arriving ? { ...page.current, view: drawn.current.view } : page.current;
  });

  useEffect(() => {
    const row = mark.current?.parentElement;
    if (!row) return undefined;
    const motion = new PaneMotionController(row);
    controller.current = motion;
    const onPress = (event: Event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('[aria-haspopup]')) motion.settleAround(target);
    };
    const stop = () => motion.stop();
    row.addEventListener('click', onPress, true);
    window.addEventListener('resize', stop);
    return () => {
      row.removeEventListener('click', onPress, true);
      window.removeEventListener('resize', stop);
      motion.stop();
      controller.current = null;
    };
  }, []);

  const before = useCallback(() => {
    const was = drawn.current;
    // The subagents a task already had when it was opened are part of its page
    // arriving, not a pane opening.
    if (was.loading && was.asked === page.current.asked) return null;
    // A window that became wide or narrow, or was only now measured.
    if (was.wide !== page.current.wide) return null;
    return controller.current?.look(was) ?? null;
  }, []);
  const after = useCallback((seen: Seen) => controller.current?.turn(seen, page.current), []);
  return (
    <>
      <span ref={mark} hidden />
      <AroundChange on={`${asked},${subagentsVisible}`} before={before} after={after} />
    </>
  );
}
