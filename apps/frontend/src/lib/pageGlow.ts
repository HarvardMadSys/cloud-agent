'use client';

import { useLayoutEffect, type RefObject } from 'react';
import { useMediaQuery } from './useMediaQuery';

/** Where the two lights of `ui-page-glow` are, in percent of the glow's box. */
export interface Glow {
  x: number;
  y: number;
  /** How far down the near light shines. */
  reach: number;
  farX: number;
  farY: number;
}

/** A place on the page, each way from 0 to 1. */
interface Place {
  across: number;
  down: number;
}

/**
 * The lights for a pointer at a place. The near one follows it, no brighter however far down it
 * reaches. The far one keeps to the other side, and passes the near one above the page's edge: over
 * one another they would leave muted text too little contrast.
 */
export function glowFor({ across, down }: Place): Glow {
  const x = 8 + 84 * across;
  const reach = 70 + 30 * down;
  const passing = Math.max(0, 0.8 - Math.abs(2 * across - 1)) / 0.8;
  return { x, y: (-12 / 78) * reach, reach, farX: 104 - x, farY: -22 - 42 * passing };
}

/** Where the lights are without a pointer. The stylesheet repeats it, for before script runs. */
export const AT_REST: Place = { across: 8 / 84, down: 8 / 30 };

const PROPERTIES: Record<keyof Glow, string> = {
  x: '--ui-glow-x',
  y: '--ui-glow-y',
  reach: '--ui-glow-reach',
  farX: '--ui-glow-far-x',
  farY: '--ui-glow-far-y',
};
const PARTS = Object.keys(PROPERTIES) as (keyof Glow)[];

/** The time in which the lights cover about two thirds of what is left of their way. */
const LAG_MS = 220;
/** Closer than this, they have arrived. */
const ARRIVED = 0.0005;
/** The glow's height (`background-size`). Scrolled past it, nothing is drawn. */
const HEIGHT = 640;

// The place the lights are drawn for, which trails the pointer: the place is smoothed and not the
// lights, so that they never meet on their way. Kept from page to page, so that they do not jump as
// the app takes the server's page over.
let shown = AT_REST;
let pointer: { x: number; y: number } | null = null;

/** Without `@property` the lights' places are inherited: each step would restyle the whole page. */
const canMove = () => typeof CSS !== 'undefined' && typeof CSS.registerProperty === 'function';

const clamp = (share: number) => Math.min(1, Math.max(0, share));

/**
 * Has the glow on `page` follow the mouse. It rests for a touch, with reduced motion and in a
 * browser without `@property`.
 */
export function useGlowFollowsPointer(page: RefObject<HTMLElement>) {
  const reduced = useMediaQuery('(prefers-reduced-motion: reduce)');
  useLayoutEffect(() => {
    const element = page.current;
    if (!element || !canMove()) return undefined;
    let frame = 0;
    let last = 0;

    const draw = () => {
      const glow = glowFor(shown);
      for (const part of PARTS) {
        element.style.setProperty(PROPERTIES[part], `${glow[part].toFixed(2)}%`);
      }
    };
    const step = (now: number) => {
      frame = 0;
      let aim = AT_REST;
      if (pointer) {
        const box = element.getBoundingClientRect();
        if (box.top < -HEIGHT || !box.width || !window.innerHeight) return;
        aim = {
          across: clamp((pointer.x - box.left) / box.width),
          down: clamp(pointer.y / window.innerHeight),
        };
      }
      // A frame's time can be a little before that of the event that asked for it.
      const share = 1 - Math.exp(-clamp((now - last) / 64) * (64 / LAG_MS));
      last = now;
      const across = aim.across - shown.across;
      const down = aim.down - shown.down;
      const arrived = Math.hypot(across, down) < ARRIVED;
      shown = arrived
        ? aim
        : { across: shown.across + across * share, down: shown.down + down * share };
      draw();
      if (!arrived) frame = requestAnimationFrame(step);
    };
    const go = () => {
      if (frame) return;
      last = performance.now();
      frame = requestAnimationFrame(step);
    };
    const moved = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse') return;
      pointer = { x: event.clientX, y: event.clientY };
      go();
    };
    const left = () => {
      if (!pointer) return;
      pointer = null;
      go();
    };

    const moving = shown !== AT_REST;
    if (reduced) {
      // At once, and not by moving there.
      shown = AT_REST;
      pointer = null;
      if (moving) draw();
      return undefined;
    }
    // Another page's lights may be on their way still.
    if (moving) {
      draw();
      go();
    }
    const root = document.documentElement;
    window.addEventListener('pointermove', moved, { passive: true });
    root.addEventListener('pointerleave', left);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('pointermove', moved);
      root.removeEventListener('pointerleave', left);
    };
  }, [page, reduced]);
}
