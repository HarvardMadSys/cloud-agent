'use client';

import { Component, type ReactNode, type RefObject } from 'react';
import { copySize, inertCopy, isInertCopy } from '@/lib/exitGhost';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_DURATION_SMOOTH_MS,
  UI_EASE,
  UI_SHIFT_SM_PX,
  UI_SPRING_SMOOTH,
  UI_STAGGER_MOST,
  UI_STAGGER_MS,
} from '@/lib/motion';

/**
 * Movement for what a change displaces. Something opens, closes, arrives or
 * leaves, the page is laid out once with the result, and everything that is
 * now somewhere else on screen slides there from where it was drawn. What the
 * change took away fades out in its old place, and what it put there fades in.
 *
 * `glideAround(element)` is called just before the change, in the press that
 * makes it: it notes where the element's surroundings are, and once the
 * change has been laid out, before it is painted, it sets them moving. A
 * change that comes from data rather than a press goes through `GlideOnChange`.
 *
 * Positions are where things are drawn on screen, scrolling included, so a
 * transcript that follows its end and one that holds the reader's place both
 * move as the reader sees them move. A second change starts from wherever the
 * first had got to.
 *
 * Only transforms and opacity are animated, only on what is in view, and
 * nothing is left on an element at rest. Code that measures a moving element
 * takes `glideShift` off what it reads. A wheel or a touch ends every glide at
 * once: the reader's own scrolling is not to be fought. With reduced motion
 * nothing moves.
 */

/** Marks a part of a list that is followed one by one, where it has no key of its own. */
export const GLIDE_ROW = 'data-glide-row';
const ROWS = `[data-block-key], [${GLIDE_ROW}]`;

/** More parts than this are another page, not a change to this one. */
const MOST_PARTS = 400;
/** A part larger than this is not worth copying for the length of an exit. */
const MOST_NODES = 600;
/** A change laid out later than this after it was announced is not drawn as one. */
const STALE_MS = 400;

const running = new Map<Element, Animation>();

/** When the change now waiting to be laid out was announced, by the page part it is in. */
const waiting = new WeakMap<Element, number>();

/** How far below its place `element` is drawn now, because it or what holds it is gliding. */
export function glideShift(element: Element): number {
  let shift = 0;
  for (const [moving, animation] of running) {
    if (animation.playState !== 'running' || !moving.contains(element)) continue;
    const { transform } = getComputedStyle(moving);
    if (transform && transform !== 'none') shift += new DOMMatrixReadOnly(transform).f;
  }
  return shift;
}

/** Ends every glide where it was going. */
export function finishGlides() {
  for (const animation of [...running.values()]) animation.cancel();
}

function settle(element: Element, animation: Animation) {
  if (running.get(element) !== animation) return;
  running.delete(element);
  if (running.size === 0) {
    window.removeEventListener('wheel', finishGlides, true);
    window.removeEventListener('touchmove', finishGlides, true);
  }
}

/** Slides `element` to its place from `from` px below it (negative: above). */
export function slideFrom(element: HTMLElement, from: number, delay = 0) {
  glide(element, [`translateY(${from}px)`, 'translateY(0)'], delay);
}

function glide(element: HTMLElement, [from, to]: [string, string], delay = 0) {
  running.get(element)?.cancel();
  const animation = element.animate([{ transform: from }, { transform: to }], {
    duration: UI_DURATION_SMOOTH_MS,
    easing: UI_SPRING_SMOOTH,
    delay,
    fill: 'backwards',
  });
  if (running.size === 0) {
    window.addEventListener('wheel', finishGlides, { capture: true, passive: true });
    window.addEventListener('touchmove', finishGlides, { capture: true, passive: true });
  }
  running.set(element, animation);
  const done = () => settle(element, animation);
  animation.finished.then(done, done);
}

/** Rows arriving together: each fades in and settles into place, one just after another. */
export function arriveInOrder(rows: readonly HTMLElement[]) {
  rows.forEach((row, index) => {
    if (!motionAllowed(row)) return;
    const delay = Math.min(index, UI_STAGGER_MOST - 1) * UI_STAGGER_MS;
    row.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: UI_DURATION_ENTER_MS,
      easing: UI_EASE,
      delay,
      fill: 'backwards',
    });
    slideFrom(row, UI_SHIFT_SM_PX, delay);
  });
}

/**
 * Fades `element` in where it stands. One that something slides across waits
 * for that to pass, so that the two are not drawn over each other: the spring
 * has done most of its way by then. With reduced motion nothing slides, and it
 * fades at once, over `UI_DURATION_FAST_MS`.
 */
export function fadeInPlace(element: HTMLElement, crossed = false) {
  if (!fadeAllowed(element)) return;
  const moves = motionAllowed(element);
  // To whatever opacity it has: a row outside a selected interval is faint.
  element.animate([{ opacity: 0, offset: 0 }], {
    duration: moves ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS,
    easing: UI_EASE,
    delay: moves && crossed ? UI_DURATION_FAST_MS : 0,
    fill: 'backwards',
  });
}

interface Box {
  top: number;
  left: number;
  width: number;
  height: number;
}

interface Part {
  element: HTMLElement;
  key: string | null;
  box: Box;
  /** Something the change may take away: it then fades out where it was. */
  leaves: boolean;
}

interface Slide {
  target: HTMLElement;
  /** Where it is laid out. */
  to: Box;
  /** How far below that it was drawn. */
  by: number;
}

export interface GlideOptions {
  /** How far up the page the surroundings go. The nearest scroller's content by default. */
  within?: Element | null;
  /** What the change may close or remove, besides the rows in the element. */
  closing?: readonly (Element | null | undefined)[];
}

function boxOf(element: Element): Box {
  const { top, left, width, height } = element.getBoundingClientRect();
  return { top, left, width, height };
}

function inView(box: Box, view: Box): boolean {
  return box.top < view.top + view.height && box.top + box.height > view.top;
}

function scrollerOf(element: Element): Element {
  for (let node = element.parentElement; node; node = node.parentElement) {
    const { overflowY } = getComputedStyle(node);
    if (overflowY === 'auto' || overflowY === 'scroll') return node;
  }
  return document.documentElement;
}

function viewOf(scroller: Element): Box {
  if (scroller !== document.documentElement) return boxOf(scroller);
  return { top: 0, left: 0, width: window.innerWidth, height: window.innerHeight };
}

/** What a transform would carry off its own ground, or that has none to move. */
function placedApart(element: HTMLElement): boolean {
  const { position, display } = getComputedStyle(element);
  return (
    display === 'inline' || display === 'contents' || position === 'sticky' || position === 'fixed'
  );
}

function menuOpen(element: Element): boolean {
  return element.querySelector('[aria-haspopup][aria-expanded="true"]') !== null;
}

/**
 * The parts of the page a change in `element` can displace: the rows in it,
 * and what stands before and after it at each level up to `root`.
 */
function partsAround(
  element: Element,
  root: Element,
  closing: ReadonlySet<Element>,
): Part[] | null {
  const parts: Part[] = [];
  const add = (node: Element, leaves: boolean) => {
    if (!(node instanceof HTMLElement) || isInertCopy(node) || !drawn(node)) return;
    const box = boxOf(node);
    if (box.width === 0 || box.height === 0) return;
    parts.push({ element: node, key: node.getAttribute('data-block-key'), box, leaves });
  };
  const rows = [...element.querySelectorAll(ROWS)];
  if (rows.length > MOST_PARTS) return null;
  const taken = new Set<Element>();
  for (const row of rows) {
    if ([...closing].some((other) => other.contains(row) || row.contains(other))) continue;
    // Outermost only, in document order: a row carries what is in it.
    if (row.parentElement && [...ancestors(row, element)].some((node) => taken.has(node))) continue;
    taken.add(row);
    add(row, true);
  }
  for (const node of closing) add(node, true);
  for (let node = element; node !== root && node.parentElement; node = node.parentElement) {
    for (const sibling of node.parentElement.children) {
      if (sibling !== node && !closing.has(sibling)) add(sibling, false);
    }
  }
  return parts.length > MOST_PARTS ? null : parts;
}

/** Whether `element` is drawn: not in a hidden box, nor in a closed `<details>`. */
export function drawn(element: Element): boolean {
  return element.checkVisibility?.() ?? element.getClientRects().length > 0;
}

function copyable(element: Element): boolean {
  return copySize(element) <= MOST_NODES;
}

function* ancestors(element: Element, top: Element) {
  for (let node = element.parentElement; node && node !== top; node = node.parentElement)
    yield node;
}

/** Runs `then` once the page has been laid out again, before it is painted. */
export function afterLayout(element: Element, then: () => void) {
  const observer = new ResizeObserver(() => {
    // Observers answer in the order they were made, so a scroll position an
    // earlier one keeps (`useConversationScroll`) is already written.
    observer.disconnect();
    then();
  });
  observer.observe(element);
}

/** Draws what left where it was, cut to what was in view, and fades it out. */
export function fadeAway(
  parts: readonly Pick<Part, 'element' | 'box'>[],
  host: Element,
  view: Box,
) {
  const shown = parts.filter((part) => copyable(part.element));
  if (!shown.length) return;
  const top = Math.max(view.top, Math.min(...shown.map(({ box }) => box.top)));
  const bottom = Math.min(
    view.top + view.height,
    Math.max(...shown.map(({ box }) => box.top + box.height)),
  );
  const layer = document.createElement('div');
  layer.setAttribute('data-exit-ghost', '');
  layer.setAttribute('aria-hidden', 'true');
  layer.setAttribute('inert', '');
  // Fixed, so it adds nothing to what the page can scroll.
  Object.assign(layer.style, {
    position: 'fixed',
    top: `${top}px`,
    left: `${view.left}px`,
    width: `${view.width}px`,
    height: `${Math.max(0, bottom - top)}px`,
    margin: '0',
    overflow: 'hidden',
    pointerEvents: 'none',
  });
  for (const { element, box } of shown) {
    const copy = inertCopy(element);
    // Nor is it a row: what looks one up by its key must not find the copy.
    for (const row of [copy, ...copy.querySelectorAll(ROWS)]) {
      row.removeAttribute(GLIDE_ROW);
    }
    copy.hidden = false;
    Object.assign(copy.style, {
      position: 'absolute',
      top: `${box.top - top}px`,
      left: `${box.left - view.left}px`,
      width: `${box.width}px`,
      maxWidth: 'none',
      margin: '0',
    });
    layer.append(copy);
  }
  host.append(layer);
  // Something above it with a transform or containment is what it is placed
  // against, instead of the window.
  const at = layer.getBoundingClientRect();
  layer.style.top = `${top - (at.top - top)}px`;
  layer.style.left = `${view.left - (at.left - view.left)}px`;
  const remove = () => layer.remove();
  layer
    .animate([{ opacity: 1 }, { opacity: 0 }], {
      duration: UI_DURATION_EXIT_MS,
      easing: UI_EASE,
      fill: 'forwards',
    })
    .finished.then(remove, remove);
}

/** Fades in what the change put beside `element`, in its place, at each level up to `root`. */
function bringIn(
  element: Element,
  root: Element,
  known: ReadonlySet<Element>,
  slides: readonly Slide[],
  view: Box,
) {
  const added: { node: HTMLElement; box: Box }[] = [];
  for (let node = element; node !== root && node.parentElement; node = node.parentElement) {
    for (const sibling of node.parentElement.children) {
      if (sibling === node || known.has(sibling) || !(sibling instanceof HTMLElement)) continue;
      if (isInertCopy(sibling) || !drawn(sibling) || sibling.getAnimations().length) continue;
      const box = boxOf(sibling);
      if (box.height > 0 && inView(box, view)) added.push({ node: sibling, box });
    }
  }
  for (const { node, box } of added) fadeInPlace(node, crossed(box, slides));
}

/** Whether one of `slides` passes over `box` on its way. */
export function crossed(box: Box, slides: readonly Omit<Slide, 'target'>[]): boolean {
  return slides.some(({ to, by }) => {
    const top = to.top + Math.min(by, 0);
    const bottom = to.top + to.height + Math.max(by, 0);
    return top < box.top + box.height && bottom > box.top;
  });
}

/**
 * While what is in `root` moves, nothing sliding past its end makes the page
 * longer. `slides` are what is about to move: without one that starts past the
 * end there is nothing to cut, and cutting has the browser go over the whole
 * of a long page twice.
 */
export function clipWhileMoving(root: HTMLElement, slides: readonly Omit<Slide, 'target'>[]) {
  const end = root.getBoundingClientRect().bottom;
  if (!slides.some(({ to, by }) => by > 0 && to.top + to.height + by > end)) return;
  if (root.dataset.gliding !== undefined) return;
  root.dataset.gliding = '';
  const release = () => {
    if ([...running.keys()].some((element) => root.contains(element))) {
      Promise.allSettled([...running.values()].map((animation) => animation.finished)).then(
        release,
      );
      return;
    }
    delete root.dataset.gliding;
  };
  release();
}

function stillThere(part: Part, element: Element): HTMLElement | null {
  if (part.element.isConnected) return drawn(part.element) ? part.element : null;
  if (part.key === null) return null;
  return element.querySelector<HTMLElement>(`[data-block-key="${CSS.escape(part.key)}"]`);
}

/** Notes where `element`'s surroundings are, and slides them once the change is laid out. */
export function glideAround(element: HTMLElement | null, options: GlideOptions = {}): void {
  if (!element?.isConnected || typeof ResizeObserver === 'undefined') return;
  if (!motionAllowed(element) || document.visibilityState === 'hidden') return;
  const scroller = scrollerOf(element);
  const root = options.within ?? childHolding(scroller, element);
  if (!(root instanceof HTMLElement) || !root.contains(element)) return;
  // One too large to copy leaves row by row instead: only what is in view is drawn.
  const closing = new Set(
    (options.closing ?? []).filter((node): node is Element => !!node && copyable(node)),
  );
  const began = performance.now();
  // A second change before the first is drawn is drawn with it, from what the
  // reader last saw: the page between the two was never on screen.
  if (began - (waiting.get(root) ?? Number.NEGATIVE_INFINITY) < STALE_MS) return;
  const parts = partsAround(element, root, closing);
  if (!parts) return;
  waiting.set(root, began);

  afterLayout(root, () => {
    waiting.delete(root);
    if (!element.isConnected || performance.now() - began > STALE_MS) return;
    const view = viewOf(scroller);
    const left: Part[] = [];
    const moved: { target: HTMLElement; from: Box }[] = [];
    for (const part of parts) {
      const target = stillThere(part, element);
      if (target) moved.push({ target, from: part.box });
      else if (part.leaves && inView(part.box, view)) left.push(part);
    }
    // Read from where each is laid out: a glide under way is taken off, and
    // the new one starts from where that had drawn it.
    const slides = moved.flatMap(({ target, from }): Slide[] => {
      const own = running.get(target);
      const at = boxOf(target);
      const to = own ? { ...at, top: at.top - ownShift(target) } : at;
      if (!inView(from, view) && !inView(to, view)) return [];
      // From out of view, it comes in from just past the edge.
      const start = Math.max(view.top - to.height, Math.min(from.top, view.top + view.height));
      return Math.abs(start - to.top) >= 1 ? [{ target, to, by: start - to.top }] : [];
    });
    for (const { target, by } of slides) {
      if (!placedApart(target) && !menuOpen(target)) slideFrom(target, by);
    }
    const known = new Set<Element>(parts.map((part) => part.element));
    for (const { target } of moved) known.add(target);
    bringIn(element, root, known, slides, view);
    // Of the page: a narrower `within` only says which parts move.
    const page = childHolding(scroller, element);
    if (page instanceof HTMLElement) clipWhileMoving(page, slides);
    // Beside the element, which may itself be hidden now.
    if (left.length) fadeAway(left, element.parentElement ?? root, view);
  });
}

/**
 * Brings in `element`, which a change drawn by `glideAround` put under `before`. Call it in that
 * change's layout effect. It fades in and slides as far as `before` does, so that neither is drawn
 * over the other on the way; where that stays still, it settles the last few pixels.
 */
export function arriveUnder(element: HTMLElement, before: Element | null): void {
  if (typeof ResizeObserver === 'undefined' || !motionAllowed(element)) return;
  element.animate([{ opacity: 0 }, { opacity: 1 }], {
    duration: UI_DURATION_ENTER_MS,
    easing: UI_EASE,
  });
  // `glideAround` was called before the change, so its observer has set `before` moving by now.
  afterLayout(element, () => {
    const to = boxOf(element);
    const by = (before && ownShift(before)) || 2 * UI_SHIFT_SM_PX;
    slideFrom(element, by);
    const page = childHolding(scrollerOf(element), element);
    if (page instanceof HTMLElement) clipWhileMoving(page, [{ to, by }]);
  });
}

/**
 * Call just before a change of height, as `glideAround`: `ground`, a plain
 * colour behind what is about to slide, keeps its lower edge with it. Else a
 * header that opens would hide at once what has still to move out of its way.
 */
export function glideGround(ground: HTMLElement | null | undefined): void {
  if (!ground || typeof ResizeObserver === 'undefined' || waiting.has(ground)) return;
  if (!motionAllowed(ground) || document.visibilityState === 'hidden') return;
  const { height } = ground.getBoundingClientRect();
  waiting.set(ground, performance.now());
  afterLayout(ground, () => {
    waiting.delete(ground);
    const to = ground.offsetHeight;
    if (to > 0 && Math.abs(height - to) >= 1) {
      glide(ground, [`scaleY(${height / to})`, 'scaleY(1)']);
    }
  });
}

/** How far below its place `element`'s own glide draws it, leaving out what holds it. */
export function ownShift(element: Element): number {
  const { transform } = getComputedStyle(element);
  return transform && transform !== 'none' ? new DOMMatrixReadOnly(transform).f : 0;
}

/** The scroller's child that holds `element`, or the scroller where it is the element's parent. */
function childHolding(scroller: Element, element: Element): Element {
  let node = element;
  while (node.parentElement && node.parentElement !== scroller) node = node.parentElement;
  return node === element ? scroller : node;
}

interface GlideOnChangeProps {
  /** The change to draw: when it differs from the last, the surroundings glide. */
  on: string | number;
  /** The element the change happens in. */
  target: RefObject<HTMLElement | null>;
  /** What the page shows; another one is a new page, not a change to this one. */
  scope?: string;
  /**
   * Whether the reader is watching changes come, rather than history being
   * read. Asked of the moment before the change, so the one that ends a run
   * still counts.
   */
  enabled?: boolean;
  within?: () => Element | null;
  children?: ReactNode;
}

/**
 * Glides what a change in the data displaces. React gives a class, and only a
 * class, a look at the page before a commit changes it
 * (`getSnapshotBeforeUpdate`), which is where the surroundings are noted.
 */
export class GlideOnChange extends Component<GlideOnChangeProps> {
  /**
   * When the reader was last known to be watching. A run's end can reach the
   * page in two commits, the first saying it is over and the second folding
   * its steps, and both belong to what they watched.
   */
  private watchedAt = Number.NEGATIVE_INFINITY;

  getSnapshotBeforeUpdate(previous: GlideOnChangeProps): null {
    const { on, scope } = this.props;
    if (previous.scope !== scope) this.watchedAt = Number.NEGATIVE_INFINITY;
    else if (previous.enabled !== false) this.watchedAt = performance.now();
    if (previous.on !== on && performance.now() - this.watchedAt < STALE_MS) {
      glideAround(this.props.target.current, { within: this.props.within?.() });
    }
    return null;
  }

  // React asks for this beside `getSnapshotBeforeUpdate`; the glide starts itself.
  componentDidUpdate(): void {}

  render(): ReactNode {
    return this.props.children ?? null;
  }
}
