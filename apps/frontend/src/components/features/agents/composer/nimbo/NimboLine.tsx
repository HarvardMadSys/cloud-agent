'use client';

import { useLayoutEffect, useRef, type MouseEvent, type PointerEvent, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import type { NimboSays } from './reactions';
import { useSpeaksInPlace } from './useSpeaksInPlace';

/**
 * Makes `bubble` as wide as the longest of its lines. Two balanced lines are shorter than the
 * room they were given, which would stay empty on the side of the tail.
 */
function useHugsWords(bubble: RefObject<HTMLElement | null>, words: string) {
  useLayoutEffect(() => {
    const element = bubble.current;
    if (!element) return undefined;
    const hug = () => {
      element.style.width = '';
      const range = document.createRange();
      range.selectNodeContents(element);
      // No layout, no lines: under a test without a browser.
      const lines = typeof range.getClientRects === 'function' ? [...range.getClientRects()] : [];
      if (lines.length === 0) return;
      const wide =
        Math.max(...lines.map((line) => line.right)) - Math.min(...lines.map((line) => line.left));
      const { paddingLeft, paddingRight, borderLeftWidth, borderRightWidth } =
        getComputedStyle(element);
      const around = [paddingLeft, paddingRight, borderLeftWidth, borderRightWidth]
        .map(parseFloat)
        .reduce((sum, part) => sum + part, 0);
      element.style.width = `${Math.ceil(wide + around)}px`;
    };
    hug();
    window.addEventListener('resize', hug);
    return () => window.removeEventListener('resize', hug);
  }, [bubble, words]);
}

/** Up to this many letters fit on one line of the bubble. */
const ONE_LINE = 30;

/**
 * A line Nimbo says by itself, in a bubble beside it. It takes no focus and no room, and text
 * it would lie on makes way (`useSpeaksInPlace`). A press
 * sends it away, after doing what the line offers, if it offers anything. Only a line that
 * `informs` is read out, through `announcer`, which has been in the page since before the line.
 */
export function NimboLine({
  line: { reaction, text },
  announcer,
  onDismiss,
  onHold,
}: {
  line: NimboSays;
  announcer: RefObject<HTMLElement | null>;
  onDismiss: () => void;
  onHold: (held: boolean) => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const words = useRef<HTMLDivElement>(null);
  const bubbleNow = reaction.onPress ? button : words;
  useHugsWords(bubbleNow, text);
  useSpeaksInPlace(bubbleNow);
  // A finger leaves no pointer over it to wait for.
  const over = (held: boolean) => (event: PointerEvent) => {
    if (event.pointerType === 'mouse') onHold(held);
  };
  const bubble = {
    className: 'ui-nimbo-bubble ui-nimbo-line',
    'data-long': text.length > ONE_LINE ? '' : undefined,
    // The caret stays in the prompt.
    onMouseDown: (event: MouseEvent) => event.preventDefault(),
    onPointerEnter: over(true),
    onPointerLeave: over(false),
  };
  const { onPress } = reaction;
  return (
    <>
      {reaction.informs && announcer.current ? createPortal(text, announcer.current) : null}
      {onPress ? (
        <button
          ref={button}
          type="button"
          {...bubble}
          onClick={() => {
            onPress();
            onDismiss();
          }}
        >
          {text}
        </button>
      ) : (
        <div ref={words} aria-hidden="true" {...bubble} onClick={onDismiss}>
          {text}
        </div>
      )}
    </>
  );
}
