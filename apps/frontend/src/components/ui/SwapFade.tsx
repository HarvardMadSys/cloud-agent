'use client';

import type { RefObject } from 'react';
import { AroundChange } from '@/lib/aroundChange';
import { exitCopy, inertCopy, MAX_COPY_NODES, placeCopy } from '@/lib/exitGhost';
import { playFadeIn } from '@/lib/fade';
import { fadeAllowed } from '@/lib/motion';

/** What an element showed just before its content changed. */
interface Drawn {
  copy: HTMLElement;
  opacity: string;
  width: number;
  height: number;
  scrollTop: number;
}

/** The fade-in on each element, so that the next change replaces it. */
const arriving = new WeakMap<Element, Animation>();

function draw(element: HTMLElement | null): Drawn | null {
  if (!element || !fadeAllowed(element) || !element.getClientRects().length) return null;
  if (element.querySelectorAll('*').length > MAX_COPY_NODES) return null;
  return {
    copy: inertCopy(element),
    opacity: getComputedStyle(element).opacity,
    width: element.offsetWidth,
    height: element.offsetHeight,
    scrollTop: element.scrollTop,
  };
}

/** Fades `drawn` out over `element`, which fades in with its new content. */
function crossfade(
  element: HTMLElement,
  { copy, opacity, width, height, scrollTop }: Drawn,
  { fast, align }: SwapFadeProps,
) {
  // Held by the edge it shares, which stays right if the element changes width during the fade.
  const room = (element.offsetParent?.clientWidth ?? 0) - element.offsetLeft - element.offsetWidth;
  const edge = align === 'end' ? { right: room } : { left: element.offsetLeft };
  placeCopy(copy, 'absolute', { top: element.offsetTop, ...edge, width, height });
  element.after(copy);
  copy.scrollTop = scrollTop;
  exitCopy(copy, { opacity }, { opacity: 0 }, fast);
  arriving.get(element)?.cancel();
  arriving.set(element, playFadeIn(element, { quick: fast }));
}

interface SwapFadeProps {
  /** Names what `target` shows: when it changes, the old content fades into the new. */
  on: string;
  /**
   * The element whose content changes. It stays mounted through the change,
   * its parent is positioned (`relative`), and this component comes after it.
   */
  target: RefObject<HTMLElement | null>;
  /** Both ways over a hover's length, for a list the reader is waiting to choose from. */
  fast?: boolean;
  /** The edge the old and the new content share when their widths differ. */
  align?: 'start' | 'end';
}

/**
 * Crossfades the content of an element that changes in place. The new content
 * is there and answers input at once; the old is an inert copy
 * (`lib/exitGhost.tsx`) that fades out over it and takes no room. A change
 * during the fade starts from what is drawn then. Nothing moves, so with
 * reduced motion it only gets shorter.
 */
export function SwapFade(props: SwapFadeProps) {
  const { on, target } = props;
  const swap = (drawn: Drawn) => {
    if (target.current) crossfade(target.current, drawn, props);
  };
  return <AroundChange on={on} before={() => draw(target.current)} after={swap} />;
}
