'use client';

import { useLayoutEffect, useRef, type RefObject } from 'react';
import { motionAllowed, UI_DURATION_SNAPPY_MS, UI_SPRING_SNAPPY } from '@/lib/motion';

/**
 * A filled pill that travels between the segments of a bar of radio buttons
 * when another is chosen.
 *
 * At rest each segment draws its own ground, so a bar that wraps, resizes or
 * has not been laid out needs nothing measured. The pill is drawn only while
 * it travels, when the bar has `data-travelling` and its segments leave their
 * ground out (`group-data-[travelling]/pills:`).
 *
 * Scaling one rounded box from a narrow segment to a wide one would stretch
 * its corners, so the pill is two ends that only move and a middle that
 * scales between them. All three run on one curve, so they stay joined.
 *
 * The bar takes `PILL_BAR` and the hook's `bar` ref, and holds a
 * `TravellingPill` before its segments, each positioned (`relative`) and
 * holding its radio button.
 */
export const PILL_BAR = 'group/pills relative';

/** The width of an end: the radius of its corners (`rounded-md`). */
const END = 8;

const PART = 'absolute left-0 top-0 h-full bg-surface-raised';

export function TravellingPill({ pill }: { pill: RefObject<HTMLSpanElement> }) {
  return (
    // Cut to the bar, whose end the spring would carry the pill past.
    <div
      aria-hidden="true"
      className="pointer-events-none invisible absolute inset-0 overflow-hidden rounded-[inherit] drop-shadow-sm group-data-[travelling]/pills:visible"
    >
      <span ref={pill} className="absolute inset-x-0 top-0">
        <span className={`${PART} w-px origin-left`} />
        <span className={`${PART} w-2 rounded-l-md`} />
        <span className={`${PART} w-2 rounded-r-md`} />
      </span>
    </div>
  );
}

interface Place {
  x: number;
  y: number;
  width: number;
}

function segmentOf(bar: HTMLElement, value: string): HTMLElement | null {
  const radios = bar.querySelectorAll<HTMLInputElement>('input[type="radio"]');
  return [...radios].find((radio) => radio.value === value)?.parentElement ?? null;
}

function placeOf(segment: HTMLElement | null): Place | null {
  if (!segment?.offsetWidth) return null;
  return { x: segment.offsetLeft, y: segment.offsetTop, width: segment.offsetWidth };
}

/** Where the pill is drawn now, on its way. */
function drawnPlace(parts: HTMLElement[]): Place {
  const [, start, end] = parts.map(
    (part) => new DOMMatrixReadOnly(getComputedStyle(part).transform),
  );
  return { x: start.e, y: start.f, width: end.e + END - start.e };
}

/** Each part's transform for a pill at `place`. The middle goes a pixel under each end. */
function transformsAt({ x, y, width }: Place): string[] {
  return [
    `translate(${x + END - 1}px, ${y}px) scaleX(${width - 2 * END + 2})`,
    `translate(${x}px, ${y}px)`,
    `translate(${x + width - END}px, ${y}px)`,
  ];
}

/**
 * Sends the pill from the segment of the last `value` to that of the new one,
 * or from wherever it has got to. With reduced motion, or where nothing can
 * be measured, the new segment simply has its ground.
 */
export function useTravellingPill(value: string) {
  const bar = useRef<HTMLDivElement>(null);
  const pill = useRef<HTMLSpanElement>(null);
  const last = useRef(value);
  const running = useRef<Animation[]>([]);

  useLayoutEffect(() => {
    const previous = last.current;
    last.current = value;
    const [barEl, pillEl] = [bar.current, pill.current];
    if (previous === value || !barEl || !pillEl) return;
    const parts = [...pillEl.children] as HTMLElement[];
    const target = segmentOf(barEl, value);
    const to = placeOf(target);
    const travelling = running.current.length > 0;
    const from = travelling ? drawnPlace(parts) : placeOf(segmentOf(barEl, previous));
    for (const animation of running.current) animation.cancel();
    running.current = [];
    if (!target || !to || !from || !motionAllowed(pillEl)) {
      delete barEl.dataset.travelling;
      return;
    }
    pillEl.style.height = `${target.offsetHeight}px`;
    const [start, end] = [transformsAt(from), transformsAt(to)];
    const animations = parts.map((part, index) =>
      part.animate([{ transform: start[index] }, { transform: end[index] }], {
        duration: UI_DURATION_SNAPPY_MS,
        easing: UI_SPRING_SNAPPY,
        fill: 'forwards',
      }),
    );
    running.current = animations;
    barEl.dataset.travelling = '';
    const land = () => {
      if (running.current !== animations) return;
      running.current = [];
      delete barEl.dataset.travelling;
      for (const animation of animations) animation.cancel();
    };
    Promise.all(animations.map((animation) => animation.finished)).then(land, land);
  }, [value]);

  useLayoutEffect(
    () => () => {
      for (const animation of running.current) animation.cancel();
      running.current = [];
    },
    [],
  );

  return { bar, pill };
}
