'use client';

// How the follow-up composer goes between its full form and the one line it
// rests as on the Trajectory and Context tabs (`composerRest.ts`).
//
// The box has its new size at once, and its bottom edge stays where it was.
// What it kept slides to its new line, the controls fade, and the box's top
// edge travels between the two heights: for that long the frame is drawn by
// two copies of itself laid behind its content, one clipped to the bottom
// corners, which stays, and one clipped to the rest, which slides under it.
// So only transforms and opacity move, and nothing in the box is scaled.
// Turned round midway, everything starts from where it is drawn.
//
// With reduced motion the box is its new size at once and the controls fade.

import { useCallback, useEffect, useRef, type RefObject } from 'react';
import { AroundChange } from '@/lib/aroundChange';
import { drawnNow, leaveInPlace, type Drawn, type Leaving } from '@/lib/leaveInPlace';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_FAST_MS,
  UI_DURATION_SNAPPY_MS,
  UI_EASE,
  UI_SPRING_SMOOTH,
} from '@/lib/motion';

/** Marks the frame while its copies are drawn in its place (`globals.css`). */
const MORPHING = 'data-morphing';
const SHELL = 'data-composer-shell';
/** The frame's corner radius (`rounded-2xl`), and room for its shadow around a cut. */
const CORNER = 16;
const SHADOW = 12;
/** The frame's border, inside which what it holds is placed. */
const BORDER = 1;

interface SeenPart {
  drawn: Drawn;
  /** Where its text started (`textTop`). */
  text: number;
}

interface Seen {
  /** The frame's edges as drawn. */
  top: number;
  bottom: number;
  parts: Map<HTMLElement, SeenPart>;
}

/** What stands above the frame in the dock, and what is in it, one under another. */
function partsOf(frame: HTMLElement): HTMLElement[] {
  const inside = [...frame.children].flatMap((child) =>
    child instanceof HTMLFormElement ? [...child.children] : [child],
  );
  const above = [...(frame.parentElement?.children ?? [])];
  return [...above.slice(0, above.indexOf(frame)), ...inside].filter(
    (part): part is HTMLElement => part instanceof HTMLElement && !part.hasAttribute(SHELL),
  );
}

/** Where a part's text starts, which its own padding decides as well as its place. */
function textTop(part: HTMLElement): number {
  return part.getBoundingClientRect().top + Number.parseFloat(getComputedStyle(part).paddingTop);
}

class ComposerMorphController {
  private readonly moving = new Set<Animation>();
  private readonly leaving = new Map<HTMLElement, Leaving>();
  private edge: { cap: HTMLElement; remove: () => void } | null = null;

  constructor(private readonly frame: HTMLElement) {}

  look(): Seen | null {
    const { frame } = this;
    if (!fadeAllowed(frame) || !frame.getClientRects().length) return null;
    if (document.visibilityState === 'hidden') return null;
    const { top, bottom } = frame.getBoundingClientRect();
    const parts: Seen['parts'] = new Map();
    for (const part of partsOf(frame)) {
      const drawn = drawnNow(part);
      if (drawn) parts.set(part, { drawn, text: textTop(part) });
    }
    return { top: this.edge?.cap.getBoundingClientRect().top ?? top, bottom, parts };
  }

  turn(seen: Seen) {
    const { frame } = this;
    if (!frame.getClientRects().length) {
      this.stop();
      return;
    }
    this.settle();
    const returned = this.takeBack();
    const box = frame.getBoundingClientRect();
    // Another place on the page is not a change of shape: only the controls fade.
    const lower = box.bottom - seen.bottom;
    const moves = motionAllowed(frame) && Math.abs(lower) < 2;
    for (const [part, { drawn }] of seen.parts) {
      if (!part.hidden || !frame.contains(part) || this.leaving.has(part)) continue;
      this.leave(part, { ...drawn, top: drawn.top + lower });
    }
    for (const part of partsOf(frame).filter((each) => !each.hidden)) {
      const was = seen.parts.get(part);
      if (was && !returned.has(part)) {
        if (moves) this.slide(part, was.text);
      } else if (frame.contains(part)) {
        this.fadeIn(part, was?.drawn.opacity ?? 0);
      }
    }
    if (moves && Math.abs(box.top - seen.top) >= 1) this.moveEdge(seen.top, box);
  }

  /** Puts what comes back midway in the flow again, before the box is measured. */
  private takeBack(): Set<HTMLElement> {
    const returned = [...this.leaving.keys()].filter((part) => !part.hidden);
    for (const part of returned) this.leaving.get(part)?.end();
    return new Set(returned);
  }

  private track(animation: Animation) {
    this.moving.add(animation);
    const done = () => this.moving.delete(animation);
    animation.finished.then(done, done);
  }

  private leave(part: HTMLElement, drawn: Drawn) {
    const leaving = leaveInPlace(drawn, {
      position: 'absolute',
      onEnd: () => {
        if (this.leaving.get(part) === leaving) this.leaving.delete(part);
      },
    });
    this.leaving.set(part, leaving);
  }

  private fadeIn(part: HTMLElement, from: number) {
    const duration = motionAllowed(part) ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS;
    this.track(part.animate([{ opacity: from }, { opacity: 1 }], { duration, easing: UI_EASE }));
  }

  private slide(part: HTMLElement, from: number) {
    const by = from - textTop(part);
    const { position, display } = getComputedStyle(part);
    if (Math.abs(by) < 1 || display === 'none' || position === 'absolute') return;
    this.track(
      part.animate([{ transform: `translateY(${by}px)` }, { transform: 'translateY(0)' }], {
        duration: UI_DURATION_SNAPPY_MS,
        easing: UI_SPRING_SMOOTH,
      }),
    );
  }

  private moveEdge(from: number, box: DOMRect) {
    const { frame } = this;
    const height = Math.max(box.bottom - from, box.height);
    // Cut by a box that hides what passes it, not by a clip path: what slides
    // past the frame's bottom edge would otherwise lengthen the page.
    const copy = (window: { bottom: number; height: number }, shellTop: number) => {
      const holder = document.createElement('div');
      holder.setAttribute(SHELL, '');
      holder.setAttribute('aria-hidden', 'true');
      holder.style.bottom = `${window.bottom}px`;
      holder.style.height = `${window.height}px`;
      const shell = document.createElement('div');
      shell.className = 'ui-composer-shell';
      shell.style.top = `${shellTop}px`;
      shell.style.height = `${height}px`;
      holder.append(shell);
      frame.append(holder);
      return { holder, shell };
    };
    const foot = copy({ bottom: -SHADOW - BORDER, height: CORNER + SHADOW }, CORNER - height);
    const cap = copy({ bottom: CORNER - BORDER, height: height - CORNER + SHADOW }, SHADOW);
    frame.setAttribute(MORPHING, '');
    const animation = cap.shell.animate(
      [
        { transform: `translateY(${height - (box.bottom - from)}px)` },
        { transform: `translateY(${height - box.height}px)` },
      ],
      { duration: UI_DURATION_SNAPPY_MS, easing: UI_SPRING_SMOOTH, fill: 'forwards' },
    );
    // The copies have the height the box had: when it grows or shrinks under them, as with text
    // pasted into it, the movement ends and the frame draws itself.
    const resized = new ResizeObserver(() => {
      if (Math.abs(frame.getBoundingClientRect().height - box.height) >= 1) this.settle();
    });
    resized.observe(frame);
    const edge = {
      cap: cap.shell,
      remove: () => {
        if (this.edge !== edge) return;
        this.edge = null;
        resized.disconnect();
        // The frame takes its own look back at once, not over its transition.
        frame.style.transition = 'none';
        frame.removeAttribute(MORPHING);
        foot.holder.remove();
        cap.holder.remove();
        void frame.offsetHeight;
        frame.style.transition = '';
      },
    };
    this.edge = edge;
    this.track(animation);
    animation.finished.then(edge.remove, edge.remove);
  }

  /** Ends the movement, before something that opens from the box is placed. */
  settle() {
    this.edge?.remove();
    for (const animation of [...this.moving]) animation.cancel();
    this.moving.clear();
  }

  stop() {
    this.settle();
    for (const leaving of [...this.leaving.values()]) leaving.end();
  }
}

/** Draws `frame` resting and opening. It goes inside the frame, first (`AroundChange`). */
export function ComposerMorph({
  resting,
  frame,
}: {
  resting: boolean;
  frame: RefObject<HTMLElement | null>;
}) {
  const controller = useRef<ComposerMorphController | null>(null);
  useEffect(() => {
    const element = frame.current;
    if (!element) return undefined;
    const morph = new ComposerMorphController(element);
    controller.current = morph;
    const settle = (event: Event) => {
      if (event.target instanceof Element && event.target.closest('[aria-haspopup]'))
        morph.settle();
    };
    element.addEventListener('click', settle, true);
    return () => {
      element.removeEventListener('click', settle, true);
      morph.stop();
      controller.current = null;
    };
  }, [frame]);
  const before = useCallback(() => controller.current?.look() ?? null, []);
  const after = useCallback((seen: Seen) => controller.current?.turn(seen), []);
  return <AroundChange on={resting} before={before} after={after} />;
}
