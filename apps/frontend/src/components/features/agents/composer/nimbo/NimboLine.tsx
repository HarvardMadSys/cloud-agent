'use client';

import { useLayoutEffect, useRef, type MouseEvent, type PointerEvent, type RefObject } from 'react';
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
/** A number stays with the word after it ("5 days", "100 个"), a long dash with the one before. */
/** A number stays with the word after it ("5 days", "100 个"), a long dash with the one before. */
function bound(part: string, key: string) {
  return part
    .replace(/(\d) /g, '$1\u00a0')
    .split(/(\S——)/)
    .map((piece, at) =>
      at % 2 ? (
        <span key={`${key}${at}`} className="whitespace-nowrap">
          {piece}
        </span>
      ) : (
        piece
      ),
    );
}

/**
 * The words of a line, so that they break well (`bound`). The title of a task, which is the
 * reader's and may have no place to break at, breaks as its language does (`.ui-nimbo-title` in
 * globals.css).
 */
function wordsOf(text: string, title: unknown) {
  const at = typeof title === 'string' && title ? text.indexOf(title) : -1;
  if (at < 0) return bound(text, 'all');
  return (
    <>
      {bound(text.slice(0, at), 'head')}
      <span className="ui-nimbo-title">{title as string}</span>
      {bound(text.slice(at + (title as string).length), 'tail')}
    </>
  );
}

/** Up to this many letters fit on one line of the bubble. */
const ONE_LINE = 30;

/**
 * A line Nimbo says by itself, in a bubble beside it. It takes no focus and no room, and text it
 * would lie on makes way (`useSpeaksInPlace`). A press sends it away, after doing what the line
 * offers, if it offers anything. The bubble is hidden from screen readers unless it is a button:
 * `NimboMind` reads out a line that `informs`.
 */
export function NimboLine({
  line: { reaction, text },
  onDismiss,
  onHold,
}: {
  line: NimboSays;
  onDismiss: () => void;
  onHold: (held: boolean) => void;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const words = useRef<HTMLDivElement>(null);
  const bubbleNow = reaction.onPress ? button : words;
  useHugsWords(bubbleNow, text);
  useSpeaksInPlace(bubbleNow);
  // Sent away while the keyboard is on it, it hands the focus to Nimbo, which is next to it.
  const pressed = Boolean(reaction.onPress);
  useLayoutEffect(() => {
    const pressable = button.current;
    return () => {
      if (pressable && document.activeElement === pressable)
        document.querySelector<HTMLElement>('button.ui-nimbo')?.focus();
    };
  }, [pressed]);
  // It waits under a pointer and for a reader whose keyboard is on it: for either, until both go.
  const holds = useRef({ pointer: false, keys: false });
  const hold = (by: 'pointer' | 'keys', held: boolean) => {
    holds.current[by] = held;
    onHold(holds.current.pointer || holds.current.keys);
  };
  // A finger leaves no pointer over it to wait for.
  const over = (held: boolean) => (event: PointerEvent) => {
    if (event.pointerType === 'mouse') hold('pointer', held);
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
  const said = wordsOf(text, reaction.values?.title);
  return (
    <>
      {onPress ? (
        <button
          ref={button}
          type="button"
          {...bubble}
          onFocus={() => hold('keys', true)}
          onBlur={() => hold('keys', false)}
          onClick={() => {
            onPress();
            onDismiss();
          }}
        >
          {said}
        </button>
      ) : (
        <div ref={words} aria-hidden="true" {...bubble} onClick={onDismiss}>
          {said}
        </div>
      )}
    </>
  );
}
