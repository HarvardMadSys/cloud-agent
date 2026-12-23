'use client';

// The trend's change of frame, drawn as a camera would: when the shown range or the scale changes,
// what is still on screen travels from where it was to where it is now, on one spring. A plot of
// other columns, or of another quantity, has nothing in common with the last and fades in.

import { useLayoutEffect, useRef, type RefObject } from 'react';
import { playFadeIn } from '@/lib/fade';
import { fadeAllowed, motionAllowed, UI_DURATION_SMOOTH_MS, UI_SPRING_SMOOTH } from '@/lib/motion';

export interface Frame {
  /** What is drawn: two frames of one kind can be told apart only by their range and scale. */
  kind: string;
  /** The first and last request shown, and where they are drawn. */
  first: number;
  last: number;
  left: number;
  right: number;
  /** Where zero is drawn, and the pixels of one token. */
  zero: number;
  unit: number;
}

export interface Move {
  dx: number;
  dy: number;
  sx: number;
  sy: number;
}

/** Where request `index` was drawn in `frame`, by the straight line between its two ends. */
function placeIn(frame: Frame, index: number): number {
  if (frame.last === frame.first) return frame.left;
  const share = (index - frame.first) / (frame.last - frame.first);
  return frame.left + share * (frame.right - frame.left);
}

/**
 * What draws the new frame's marks where the old one had them; null when the two are the same or
 * have nothing in common.
 */
export function moveBetween(before: Frame, now: Frame): Move | null {
  if (before.kind !== now.kind || before.unit <= 0 || now.unit <= 0) return null;
  const single = now.last === now.first || before.last === before.first;
  const from = placeIn(before, now.first);
  const sx = single ? 1 : (placeIn(before, now.last) - from) / (now.right - now.left);
  const sy = before.unit / now.unit;
  const move = {
    sx,
    sy,
    dx: single ? 0 : from - now.left * sx,
    dy: before.zero - now.zero * sy,
  };
  const still =
    Math.abs(move.dx) < 0.5 &&
    Math.abs(move.dy) < 0.5 &&
    Math.abs(sx - 1) < 0.001 &&
    Math.abs(sy - 1) < 0.001;
  return still || !Number.isFinite(sx) || sx <= 0 ? null : move;
}

/**
 * Moves `plot` from the last frame drawn to this one. `width` changes are not a move. A change that
 * comes during a move goes on from where the plot is on screen.
 */
export function useTrendCamera(plot: RefObject<SVGGElement>, frame: Frame, width: number) {
  const last = useRef({ frame, width });
  useLayoutEffect(() => {
    const before = last.current;
    last.current = { frame, width };
    const group = plot.current;
    if (!group || before.width !== width) return;
    if (before.frame.kind !== frame.kind) {
      if (fadeAllowed(group)) playFadeIn(group, { quick: true });
      return;
    }
    const move = moveBetween(before.frame, frame);
    if (!move || !motionAllowed(group)) return;
    const { dx, dy, sx, sy } = move;
    const { transform: running } = getComputedStyle(group);
    const held = running && running !== 'none' ? `${running} ` : '';
    const start = `${held}translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`;
    group.animate([{ transform: start }, { transform: 'none' }], {
      duration: UI_DURATION_SMOOTH_MS,
      easing: UI_SPRING_SMOOTH,
    });
  });
}
