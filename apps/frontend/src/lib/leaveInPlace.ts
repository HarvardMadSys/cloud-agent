import { motionAllowed, UI_DURATION_EXIT_MS, UI_DURATION_FAST_MS, UI_EASE } from '@/lib/motion';

/**
 * An exit for something in the page that is too large or too alive to copy,
 * such as a pane that holds terminals and diffs. `ExitGhost` fades out a copy;
 * this draws the element itself for the length of the exit, out of the flow
 * and where it stood, after the page has already hidden it.
 *
 * The change is complete by then: the element keeps the `hidden` the page gave
 * it, is inert and is not read out, and everything around it has its new
 * place. An element the page removed is put back for the same time and taken
 * out again.
 */

type Scroll = [element: Element, top: number, left: number];

/** An element as it was drawn before a change. */
export interface Drawn {
  element: HTMLElement;
  /** Its box, without the movement below. */
  left: number;
  top: number;
  width: number;
  height: number;
  /** How far a movement under way had it from that box. */
  x: number;
  y: number;
  opacity: number;
  display: string;
  parent: ParentNode | null;
  /** What it held, where the change may empty it. */
  content: ChildNode[];
  scrolled: Scroll[];
}

/** How far a transform has moved `element`. */
export function movedBy(style: CSSStyleDeclaration): { x: number; y: number } {
  if (!style.transform || style.transform === 'none') return { x: 0, y: 0 };
  const { e, f } = new DOMMatrixReadOnly(style.transform);
  return { x: e, y: f };
}

/**
 * How `element` is drawn now, or null where it is not. With `removable`, for
 * an element the change may take out of the page or empty, what is in it and
 * where that was scrolled to are noted too: neither can be read afterwards.
 */
export function drawnNow(element: HTMLElement, removable = false): Drawn | null {
  if (!element.getClientRects().length) return null;
  const box = element.getBoundingClientRect();
  const style = getComputedStyle(element);
  const { x, y } = movedBy(style);
  const scrolled: Scroll[] = [];
  if (removable) {
    for (const part of element.querySelectorAll('*')) {
      if (part.scrollTop || part.scrollLeft) scrolled.push([part, part.scrollTop, part.scrollLeft]);
    }
  }
  return {
    element,
    left: box.left - x,
    top: box.top - y,
    width: box.width,
    height: box.height,
    x,
    y,
    opacity: Number.parseFloat(style.opacity),
    display: style.display,
    parent: element.parentNode,
    content: removable ? [...element.childNodes] : [],
    scrolled,
  };
}

/** What is put back is a picture: nothing finds it by the id its replacement may take. */
function forgetIds(node: ChildNode) {
  if (!(node instanceof Element)) return;
  node.removeAttribute('id');
  for (const part of node.querySelectorAll('[id]')) part.removeAttribute('id');
}

export interface Leaving {
  /** Whether the element is one the page removed, there only to be seen leaving. */
  putBack: boolean;
  /** Ends the exit now: the element is hidden, or gone, as the page has it. */
  end: () => void;
}

export interface LeaveOptions {
  /** Fixed for a surface of its own; absolute for a part of one that may itself be moving. */
  position: 'fixed' | 'absolute';
  /** How far to the right it goes as it fades. With reduced motion it only fades. */
  shift?: number;
  zIndex?: number;
  /** Anything else it needs to look as it did, such as a border its neighbour drew. */
  style?: Partial<Record<'boxShadow', string>>;
  onEnd?: () => void;
}

/** Something above the element may be what it is placed against, instead of the window. */
function correctPlace({ element, left, top }: Drawn) {
  const at = element.getBoundingClientRect();
  const { x, y } = movedBy(getComputedStyle(element));
  const right = left - (at.left - x);
  const down = top - (at.top - y);
  if (Math.abs(right) < 0.5 && Math.abs(down) < 0.5) return;
  element.style.setProperty('left', `${left + right}px`, 'important');
  element.style.setProperty('top', `${top + down}px`, 'important');
}

/**
 * Fades `seen.element` out from how it was drawn. Call it once the page has
 * hidden, emptied or removed it, before anything measures the page: until
 * then the browser has not dropped the element's boxes, and its scroll
 * positions and animations carry on.
 */
export function leaveInPlace(seen: Drawn, options: LeaveOptions): Leaving {
  const { element } = seen;
  const removed = !element.isConnected;
  const emptied = removed ? [] : seen.content.filter((node) => !node.isConnected);
  const added: ChildNode[] = removed ? [element] : emptied;
  if (removed) seen.parent?.append(element);
  else element.append(...emptied);
  added.forEach(forgetIds);

  // Marked as a copy is, so that nothing copies it or follows its movement.
  const marks = { 'data-exit-ghost': '', 'aria-hidden': 'true', inert: '' };
  for (const [name, value] of Object.entries(marks)) element.setAttribute(name, value);
  const style: Record<string, string> = {
    position: options.position,
    left: `${seen.left}px`,
    top: `${seen.top}px`,
    width: `${seen.width}px`,
    height: `${seen.height}px`,
    'max-width': 'none',
    'pointer-events': 'none',
    // Over the `hidden` it already has.
    display: seen.display,
  };
  if (options.zIndex !== undefined) style['z-index'] = String(options.zIndex);
  if (options.style?.boxShadow) style['box-shadow'] = options.style.boxShadow;
  for (const [name, value] of Object.entries(style)) {
    element.style.setProperty(name, value, 'important');
  }
  correctPlace(seen);
  if (added.length) {
    for (const node of added) if (node instanceof HTMLElement) stopEntrances(node);
    for (const [part, top, left] of seen.scrolled) part.scrollTo({ top, left });
  }

  const moves = motionAllowed(element);
  const to = seen.x + (moves ? (options.shift ?? 0) : 0);
  const animation = element.animate(
    [
      { opacity: seen.opacity, transform: `translate(${seen.x}px, ${seen.y}px)` },
      { opacity: 0, transform: `translate(${to}px, ${seen.y}px)` },
    ],
    {
      duration: moves ? UI_DURATION_EXIT_MS : UI_DURATION_FAST_MS,
      easing: UI_EASE,
      fill: 'forwards',
    },
  );
  let ended = false;
  const end = () => {
    if (ended) return;
    ended = true;
    for (const node of added) node.remove();
    for (const name of Object.keys(marks)) element.removeAttribute(name);
    for (const name of Object.keys(style)) element.style.removeProperty(name);
    animation.cancel();
    options.onEnd?.();
  };
  animation.finished.then(end, end);
  return { putBack: removed, end };
}

/** What is put back would otherwise play its entrance again as it leaves. */
function stopEntrances(node: HTMLElement) {
  for (const animation of node.getAnimations({ subtree: true })) {
    if (animation.effect?.getComputedTiming().iterations !== Infinity) animation.finish();
  }
}
