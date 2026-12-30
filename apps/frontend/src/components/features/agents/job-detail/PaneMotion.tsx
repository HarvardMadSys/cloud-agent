'use client';

// How the panes beside the conversation open and close: the workspace, the
// step inspector, the to-dos and subagents pane, and the subagent pane.
//
// The page is laid out once, with the result. A pane that opened then slides
// in from the right edge and fades in; the conversation, its composer with it,
// slides from where it was to where it now is; and a pane that closed fades
// out where it stood, over the conversation coming back (`leaveItself`). Full
// screen fades the pane in at its new size. Everything starts from what is
// drawn at that moment, so opening and closing in quick succession turns round
// rather than starting over. Only transforms and opacity are animated, so a
// terminal, a resizer and the header measure the final sizes from the start.
//
// On a phone a pane is a page over the conversation (`PART_PAGE`): it slides in by its whole width,
// without fading, and what it covers goes a part of the way with it. A page that takes another's
// place fades in over it. The to-dos, the subagents and a step's details rise from the foot of the
// screen there, and go back.
//
// With reduced motion nothing moves, and a pane still fades.

import { useCallback, useEffect, useRef } from 'react';
import { AroundChange } from '@/lib/aroundChange';
import { playFadeIn } from '@/lib/fade';
import { afterLayout } from '@/lib/glide';
import { translationOf } from '@/lib/geometry';
import {
  drawnNow,
  leaveItself,
  type Drawn,
  type LeaveOptions,
  type Leaving,
} from '@/lib/leaveItself';
import { fadeAllowed, motionAllowed, UI_SHIFT_LG_PX } from '@/lib/motion';
import { playSlide, playSlideAcross, playSlideOut } from '@/lib/slide';
import type { JobDetailPanels } from './useJobDetailPanels';

/** Names a pane of the row, so that this finds it: a child of the row, whose value is its name. */
const SIDE_PANE = 'data-side-pane';
/** Marks the conversation's scroller. Its one child is the column that slides. */
const CONVERSATION = 'data-conversation';
/** While the conversation slides, what is drawn past the scroller's edge does not scroll it. */
const GLIDING = 'data-gliding-x';

/** Marks a pane that is a page over the others. */
const PAGE = 'data-page';
/** Marks one that rises from the foot of a phone's screen. */
const FOOT = 'data-foot';
/** How much of its width a page takes what it covers along. */
const TAKEN_ALONG = 0.3;

/**
 * A pane beside the conversation, a sheet over the page, the whole window, or on a phone a page or
 * a sheet at the foot of the screen.
 */
type Place = 'beside' | 'sheet' | 'full' | 'page' | 'foot';

interface SeenPane extends Drawn {
  place: Place;
  /** Whether it was still on its way in or out. */
  moving: boolean;
}

interface Seen extends PanePage {
  panes: Map<string, SeenPane>;
  /** Where the conversation's column was drawn from. */
  column: number | null;
}

/** How a page comes or goes: what it is over, or in the place of another page. */
interface PageTurn {
  over: HTMLElement | null;
  inPlace: boolean;
}

/** The task's page the panes are beside. Another view is not slid into. */
interface PanePage {
  view: string;
  /** On a phone, the selected view, and the part shown over it or `chat`. */
  tab: string;
  part: string;
}

/**
 * Whether a phone's page takes the place of another. One opened over the view under it, or closed
 * from there, slides.
 */
function takesPlace(from: PanePage, to: PanePage): boolean {
  if (from.part === to.part || from.part === 'chat' || to.part === 'chat') return false;
  return from.tab !== to.tab || (from.part !== from.tab && to.part !== to.tab);
}

function placeOf(pane: HTMLElement): Place {
  if (pane.hasAttribute(FOOT)) return 'foot';
  if (pane.hasAttribute(PAGE)) return 'page';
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
  /** What a page takes along, on its way there or back. */
  private readonly along = new Map<HTMLElement, Animation>();
  private glide: Glide | null = null;
  /** The slide waiting for the page to be laid out, and where the column was drawn before it. */
  private due: { from: number; callOff: () => void } | null = null;

  constructor(private readonly row: HTMLElement) {}

  private column(): HTMLElement | null {
    const column = this.row.querySelector(`[${CONVERSATION}]`)?.firstElementChild;
    return column instanceof HTMLElement ? column : null;
  }

  private panes(): HTMLElement[] {
    return [...this.row.querySelectorAll<HTMLElement>(`:scope > [${SIDE_PANE}]`)];
  }

  look({ view, tab, part }: PanePage): Seen | null {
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
    return { view, tab, part, panes, column: this.columnLeft() };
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

  turn(seen: Seen, page: PanePage) {
    const shown = this.shown(seen);
    const inPlace = takesPlace(seen, page);
    // First what left: nothing may measure the page before it is drawn again.
    this.leaveAll(seen, shown, inPlace);
    for (const [name, pane] of shown) {
      const was = seen.panes.get(name);
      const returning = this.leaving.get(name);
      returning?.end();
      // A sheet that opened as this one left may have made it inert, and give
      // that back as it closes.
      pane.removeAttribute('inert');
      if (!was || returning) {
        if (placeOf(pane) === 'foot') this.rise(pane, was);
        else if (placeOf(pane) !== 'page') this.enter(pane, was);
        else this.enterPage(pane, was, { over: this.under(name, shown), inPlace });
      } else if (was.place !== placeOf(pane)) this.crossfade(pane, was);
      else if (inPlace && was.place === 'page') this.fadeContent(pane);
    }
    this.settleColumn();
    if (seen.view === page.view && seen.column !== null && !this.along.size)
      this.slide(seen.column);
  }

  private leaveAll({ panes }: Seen, shown: Map<string, HTMLElement>, inPlace: boolean) {
    for (const [name, was] of panes) {
      if (shown.has(name) || this.leaving.has(name)) continue;
      // The view under a part of the workspace that stays goes unseen.
      const covered = name === 'view' && panes.has('workspace') && shown.has('workspace');
      if (was.place !== 'page') this.leave(name, was);
      else if (!covered) this.leavePage(was, { name, over: this.under(name, shown), inPlace });
    }
  }

  /** What the page `name` covers: the page before it, or the conversation and its message box. */
  private under(name: string, shown: Map<string, HTMLElement>): HTMLElement | null {
    const page = name === 'workspace' ? shown.get('view') : undefined;
    return page ?? this.row.querySelector(`[${CONVERSATION}]`)?.parentElement ?? null;
  }

  private takeAlong(under: HTMLElement | null, away: boolean) {
    if (!under || !motionAllowed(under)) return;
    const moving = this.along.get(under);
    const far = -TAKEN_ALONG * this.row.clientWidth;
    const from = moving ? translationOf(under).x : away ? 0 : far;
    moving?.cancel();
    // Once a page covers it, it is back in its place, unseen.
    const animation = playSlideOut(
      under,
      `translateX(${from}px)`,
      `translateX(${away ? far : 0}px)`,
    );
    this.along.set(under, animation);
    const settle = () => {
      if (this.along.get(under) !== animation) return;
      animation.cancel();
      this.along.delete(under);
    };
    animation.finished.then(settle, settle);
  }

  private enterPage(pane: HTMLElement, was: SeenPane | undefined, { over, inPlace }: PageTurn) {
    this.cancelEntrance(pane);
    if (inPlace || !motionAllowed(pane)) {
      this.track(pane, [playFadeIn(pane, { from: was?.opacity })]);
      return;
    }
    this.track(pane, [playSlide(pane, { x: was ? was.x : this.row.clientWidth })]);
    this.takeAlong(over, true);
  }

  /** Another part in the same page. */
  private fadeContent(page: HTMLElement) {
    for (const part of page.children) if (part.getClientRects().length) playFadeIn(part);
  }

  private leavePage(was: SeenPane, { name, over, inPlace }: PageTurn & { name: string }) {
    this.cancelEntrance(was.element);
    this.leaveBy(name, was, {
      shift: inPlace ? 0 : this.row.clientWidth - was.x,
      opaque: inPlace || motionAllowed(this.row),
      zIndex: inPlace ? 19 : 20,
    });
    if (!inPlace) this.takeAlong(over, false);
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

  private enter(pane: HTMLElement, was: SeenPane | undefined) {
    this.cancelEntrance(pane);
    // The seam beside it comes with it. A pane turned round has one already drawn in it.
    const seam = pane.previousElementSibling;
    const parts = [pane];
    if (seam instanceof HTMLElement && seam.getAttribute('role') === 'separator') parts.push(seam);
    const from = was?.opacity ?? 0;
    const animations = parts.map((part) => playFadeIn(part, { from }));
    if (motionAllowed(pane)) {
      const x = was?.x ?? UI_SHIFT_LG_PX;
      for (const part of parts) animations.push(playSlide(part, { x }));
    }
    this.track(pane, animations);
  }

  /** To or from full screen: the pane has its new size at once, and fades in at it. */
  private crossfade(pane: HTMLElement, was: SeenPane) {
    this.cancelEntrance(pane);
    this.track(pane, [playFadeIn(pane, { from: was.moving ? was.opacity : 0 })]);
  }

  private rise(pane: HTMLElement, was: SeenPane | undefined) {
    this.cancelEntrance(pane);
    const rising = motionAllowed(pane)
      ? playSlide(pane, { y: was ? was.y : pane.offsetHeight })
      : playFadeIn(pane, { from: was?.opacity });
    this.track(pane, [rising]);
  }

  private leave(name: string, was: SeenPane) {
    this.cancelEntrance(was.element);
    if (was.place === 'foot') {
      const opaque = motionAllowed(this.row);
      this.leaveBy(name, was, { drop: was.height - was.y, opaque, zIndex: 40 });
      return;
    }
    const beside = was.place === 'beside';
    this.leaveBy(name, was, {
      // A pane as large as the window would bare the page along its edge.
      shift: was.place !== 'full' ? UI_SHIFT_LG_PX - was.x : 0,
      // Over the composer, which stays above the transcript; a sheet stays over the page.
      zIndex: beside ? 10 : 40,
      // The seam that drew the edge is gone.
      style: beside ? { boxShadow: '-1px 0 0 rgb(var(--ui-border))' } : undefined,
    });
  }

  private leaveBy(name: string, was: SeenPane, options: Omit<LeaveOptions, 'position' | 'onEnd'>) {
    const leaving = leaveItself(was, {
      ...options,
      position: 'fixed',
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
    const callOff = afterLayout(column, () => {
      this.due = null;
      this.slideColumn(column, scroller, from);
    });
    this.due = { from, callOff };
  }

  private slideColumn(column: HTMLElement, scroller: HTMLElement, from: number) {
    const box = column.getBoundingClientRect();
    const by = from - box.left;
    if (Math.abs(by) < 1) return;
    const opened: HTMLElement[] = [];
    const view = scroller.getBoundingClientRect();
    const inner = isTall(box, view) ? partsInView(column, view, opened) : null;
    const parts = inner ?? [column];
    const animations = parts.map((part) => playSlideAcross(part, by));
    const glide = { scroller, parts, animations, opened };
    this.glide = glide;
    scroller.setAttribute(GLIDING, '');
    for (const part of opened) part.style.setProperty('overflow-clip-margin', '100vw');
    // What floats over the column keeps to the scroller's edges, and its place there is new.
    for (const layer of scroller.parentElement?.children ?? []) {
      if (layer !== scroller) playFadeIn(layer);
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
    this.due?.callOff();
    this.due = null;
    const glide = this.glide;
    this.glide = null;
    if (!glide) return;
    glide.scroller.removeAttribute(GLIDING);
    for (const part of glide.opened) part.style.removeProperty('overflow-clip-margin');
    for (const animation of glide.animations) animation.cancel();
  }

  /** Ends everything where it was going. */
  stop() {
    this.settleColumn();
    for (const animation of this.along.values()) animation.cancel();
    this.along.clear();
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
    | 'tab'
    | 'column'
    | 'phone'
    | 'partPage'
    | 'workspaceTab'
    | 'workspaceOpen'
    | 'workspaceFullScreen'
    | 'inspector'
    | 'wideLayout'
  >;
  /** Chat shows a subagent's own conversation. */
  showingSubagent: boolean;
  activityVisible: boolean;
  subagentsVisible: boolean;
  /** The task's events are still being read. */
  loading: boolean;
}) {
  const view = showingSubagent ? 'subagent' : panels.column;
  const { phone, tab } = panels;
  const part = !phone ? 'chat' : panels.workspaceOpen ? panels.workspaceTab : tab;
  /** The panes a reader opens, and the one that shows by itself once there are subagents. */
  const asked = [
    panels.partPage !== null,
    part,
    panels.workspaceOpen,
    panels.workspaceFullScreen,
    panels.inspector !== null,
    activityVisible,
  ].join();
  const mark = useRef<HTMLSpanElement>(null);
  const controller = useRef<PaneMotionController | null>(null);
  const layout = phone ? 'phone' : panels.wideLayout ? 'wide' : 'narrow';
  const now = { view, tab, part, asked, loading, layout };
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
    const stop = () => motion.stop();
    window.addEventListener('resize', stop);
    return () => {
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
    if (was.layout !== page.current.layout) return null;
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
