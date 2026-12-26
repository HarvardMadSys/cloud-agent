'use client';

import { useLayoutEffect, type RefObject } from 'react';

/** The part of a line's height, at its top and at its bottom, that holds no letters. */
const LINE_SPACE = 0.12;

/** Where the words of `text` are, line by line. */
function lines(text: HTMLElement): DOMRect[] {
  const range = document.createRange();
  range.selectNodeContents(text);
  // No layout, no lines: under a test without a browser.
  return typeof range.getClientRects === 'function' ? [...range.getClientRects()] : [];
}

const covers = (over: DOMRect, line: DOMRect) =>
  line.left < over.right &&
  line.right > over.left &&
  line.top + line.height * LINE_SPACE < over.bottom &&
  line.bottom - line.height * LINE_SPACE > over.top;

/**
 * While `bubble` is open, the text it would cover is not shown: Nimbo speaks in its place. The
 * text keeps its room and stays in the accessibility tree, and is back when the bubble closes
 * (`.ui-yields-to-nimbo` in globals.css). Text the bubble does not reach stays. Such text is
 * marked `data-yields-to-nimbo` and has that class.
 */
export function useSpeaksInPlace(bubble: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const element = bubble.current;
    if (!element) return undefined;
    const texts = () => document.querySelectorAll<HTMLElement>('[data-yields-to-nimbo]');
    const measure = () => {
      const over = element.getBoundingClientRect();
      for (const text of texts()) {
        text.toggleAttribute(
          'data-nimbo-speaks',
          lines(text).some((line) => covers(over, line)),
        );
      }
    };
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(element);
    window.addEventListener('resize', measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', measure);
      for (const text of texts()) text.removeAttribute('data-nimbo-speaks');
    };
  }, [bubble]);
}
