'use client';

import { Component, type RefObject } from 'react';
import { inertCopy, MAX_COPY_NODES } from '@/lib/exitGhost';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_EASE,
} from '@/lib/motion';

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
function crossfade(element: HTMLElement, drawn: Drawn, { fast, align }: SwapFadeProps) {
  const quick = fast || !motionAllowed(element);
  const { copy } = drawn;
  // Held by the edge it shares, which stays right if the element changes width during the fade.
  const room = (element.offsetParent?.clientWidth ?? 0) - element.offsetLeft - element.offsetWidth;
  const edge = align === 'end' ? { right: `${room}px` } : { left: `${element.offsetLeft}px` };
  Object.assign(copy.style, {
    position: 'absolute',
    top: `${element.offsetTop}px`,
    ...edge,
    width: `${drawn.width}px`,
    height: `${drawn.height}px`,
    maxWidth: 'none',
    margin: '0',
  });
  element.after(copy);
  copy.scrollTop = drawn.scrollTop;
  const remove = () => copy.remove();
  copy
    .animate([{ opacity: drawn.opacity }, { opacity: 0 }], {
      duration: quick ? UI_DURATION_FAST_MS : UI_DURATION_EXIT_MS,
      easing: UI_EASE,
      fill: 'forwards',
    })
    .finished.then(remove, remove);
  arriving.get(element)?.cancel();
  arriving.set(
    element,
    element.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: quick ? UI_DURATION_FAST_MS : UI_DURATION_ENTER_MS,
      easing: UI_EASE,
    }),
  );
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
 *
 * React gives a class, and only a class, a look at the page before a commit
 * changes it (`getSnapshotBeforeUpdate`), which is where the copy is made.
 */
export class SwapFade extends Component<SwapFadeProps> {
  getSnapshotBeforeUpdate(previous: SwapFadeProps): Drawn | null {
    return previous.on === this.props.on ? null : draw(this.props.target.current);
  }

  componentDidUpdate(_props: SwapFadeProps, _state: unknown, drawn: Drawn | null): void {
    const element = this.props.target.current;
    if (drawn && element) crossfade(element, drawn, this.props);
  }

  render() {
    return null;
  }
}
